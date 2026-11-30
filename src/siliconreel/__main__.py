"""Command-line entry point: ``siliconreel serve|submit|drain|system``.

``serve`` is the normal mode: it starts the HTTP API and the background worker.
``drain`` runs the queue once and exits, which is handy for scripted batches and
for CI smoke tests that should not leave a server behind.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import uvicorn

from siliconreel import __version__
from siliconreel.adapters import build_adapters
from siliconreel.api import create_app
from siliconreel.db import Store
from siliconreel.host import describe_host
from siliconreel.i18n import detect_locale, translate
from siliconreel.models import GenerationRequest, Mode
from siliconreel.preflight import Preflight
from siliconreel.settings import Settings
from siliconreel.worker import Worker


def build_parser() -> argparse.ArgumentParser:
    """Describe the CLI surface."""
    parser = argparse.ArgumentParser(
        prog="siliconreel",
        description="Local video generation for Apple Silicon.",
    )
    parser.add_argument("--version", action="version", version=f"siliconreel {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    serve = subparsers.add_parser("serve", help="Run the API and the job worker.")
    _add_common(serve)
    serve.add_argument("--host", default=None, help="Bind address (default 127.0.0.1).")
    serve.add_argument("--port", type=int, default=None, help="Bind port (default 8765).")
    serve.add_argument(
        "--no-worker", action="store_true", help="Serve the API without running jobs."
    )
    serve.add_argument("--log-level", default="info")

    submit = subparsers.add_parser("submit", help="Queue one job.")
    _add_common(submit)
    submit.add_argument("--model", default="h3", choices=sorted(build_adapters()))
    submit.add_argument("--mode", default="t2v", choices=[mode.value for mode in Mode])
    submit.add_argument("--prompt", required=True)
    submit.add_argument("--width", type=int, default=832)
    submit.add_argument("--height", type=int, default=480)
    submit.add_argument("--frames", type=int, default=56)
    submit.add_argument("--steps", type=int, default=16)
    submit.add_argument("--seed", type=int, default=6)
    submit.add_argument("--negative-prompt", default="")
    submit.add_argument("--image", default=None)
    submit.add_argument("--upscale", type=int, default=1, choices=[1, 2])
    submit.add_argument("--no-preflight", action="store_true")

    drain = subparsers.add_parser("drain", help="Process the queue once, then exit.")
    _add_common(drain)

    subparsers.add_parser("system", help="Print host diagnostics as JSON.")
    return parser


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", type=Path, default=None, help="Override the data directory.")
    parser.add_argument("--lang", default=None, help="Message language: en or zh-CN.")


def _settings(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env()
    if getattr(args, "data_dir", None) is not None:
        settings = Settings(data_dir=args.data_dir, locale=settings.locale)
    if getattr(args, "lang", None):
        settings.locale = args.lang
    return settings


def _locale(args: argparse.Namespace) -> str:
    return detect_locale(getattr(args, "lang", None))


def _open(args: argparse.Namespace) -> tuple[Settings, Store, dict[str, Any], Worker]:
    settings = _settings(args)
    settings.ensure_directories()
    store = Store(settings.database_path)
    recovered = store.recover_active_jobs()
    if recovered:
        print(translate("cli.recovered", locale=_locale(args), count=recovered))
    adapters = build_adapters()
    preflight = Preflight(adapters, disk_root=settings.output_path)
    worker = Worker(
        store,
        adapters,
        preflight,
        output_dir=settings.output_path,
        work_dir=settings.work_path,
    )
    return settings, store, adapters, worker


def main(argv: list[str] | None = None) -> int:
    """Run the CLI. Returns a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "serve"

    if command == "system":
        print(json.dumps(describe_host(), indent=2, ensure_ascii=False))
        return 0

    if command == "serve":
        return _serve(args)
    if command == "submit":
        return _submit(args)
    if command == "drain":
        return _drain(args)

    parser.print_help()
    return 2


def _serve(args: argparse.Namespace) -> int:
    settings, store, adapters, worker = _open(args)
    preflight = Preflight(adapters, disk_root=settings.output_path)
    app = create_app(
        store=store,
        worker=worker,
        adapters=adapters,
        preflight=preflight,
        settings=settings,
        start_worker=not getattr(args, "no_worker", False),
    )
    host = getattr(args, "host", None) or settings.host
    port = getattr(args, "port", None) or settings.port
    print(
        translate(
            "cli.serving",
            locale=_locale(args),
            host=host,
            port=port,
            data_dir=str(settings.data_dir),
        )
    )
    try:
        uvicorn.run(app, host=host, port=port, log_level=getattr(args, "log_level", "info"))
    finally:
        store.close()
    return 0


def _submit(args: argparse.Namespace) -> int:
    settings, store, adapters, _worker = _open(args)
    request = GenerationRequest(
        model=args.model,
        mode=Mode(args.mode),
        prompt=args.prompt,
        width=args.width,
        height=args.height,
        frames=args.frames,
        steps=args.steps,
        seed=args.seed,
        negative_prompt=args.negative_prompt,
        image=args.image,
        upscale=args.upscale,
    )
    if not args.no_preflight:
        preflight = Preflight(adapters, disk_root=settings.output_path)
        blocking = [item for item in preflight.check(request) if item.blocking]
        if blocking:
            for item in blocking:
                print(
                    f"{item.code}: "
                    f"{translate(item.message_key, locale=_locale(args), **item.params)}",
                    file=sys.stderr,
                )
            store.close()
            return 1
    job = store.create_job(request)
    print(job.id)
    store.close()
    return 0


def _drain(args: argparse.Namespace) -> int:
    _settings, store, _adapters, worker = _open(args)
    try:
        completed = asyncio.run(worker.drain())
    finally:
        store.close()
    print(translate("cli.drained", locale=_locale(args), count=completed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

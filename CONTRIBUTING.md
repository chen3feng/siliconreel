# Contributing

**English** | [简体中文](CONTRIBUTING.zh-CN.md)

Thanks for taking the time to contribute. This project favours small, focused
changes with tests over large rewrites.

## Development setup

```bash
git clone https://github.com/chen3feng/siliconreel.git
cd siliconreel
uv venv
uv pip install -e ".[dev]"
```

Python 3.11 or newer. The test suite does not need model weights, a GPU, or
`ffmpeg` — everything that would touch them is injected or mocked.

## Before opening a pull request

```bash
ruff check .
ruff format --check .
mypy
pytest --cov
```

All four run in CI on Linux, macOS and Windows. A pull request that only
changes documentation still runs them, because the docs tests check that the
English and Chinese catalogs and documents stay consistent.

## What to test

- **Adapters** — assert the argv that `build_command` produces. Do not spawn a
  real backend in tests.
- **Preflight** — every rule exists because of a real failure; add a test that
  pins the failure mode, not just the happy path.
- **Worker** — use `FakeAdapter` from `tests/conftest.py`. For success paths,
  monkeypatch `siliconreel.worker.probe_video`.
- **i18n** — any new user-visible message needs a key in **both**
  `locales/en.json` and `locales/zh-CN.json`, with identical placeholders.

## Adding a backend

1. Create `src/siliconreel/adapters/<name>.py`.
2. Implement `spec`, `environment_issues`, `build_command`, `parse_progress`
   and `verify_output` (subclass `BaseAdapter` for the last two).
3. Register it in `adapters/__init__.py`.
4. Add `model.<name>.name` and `model.<name>.description` to both catalogs.
5. Add a test module that asserts the command line for every supported mode.
6. Document any new environment variables in both configuration docs.

## Web UI

The UI lives in `src/siliconreel/web/` — `index.html`, `app.js`, `styles.css`
and a vendored `vendor/alpine.min.js`. There is deliberately no build step, no
package manager and no CDN, so the page works offline and ships in the wheel.

- Run `siliconreel serve` and open <http://127.0.0.1:8765/>.
- UI strings are the `ui.*` keys in both catalogs. `tests/test_web.py` fails
  when the UI uses a key that is missing, or when a declared key is unused.
- Keep the server authoritative: do not reimplement frame or resolution rules
  in JavaScript. Call `/api/v1/preflight` and render its issues.
- `app.js` must load before Alpine; the vendored build starts as soon as it
  executes. `index.html` keeps that order.
- When upgrading Alpine, replace the vendored file and name the version in the
  commit message.

## Commit messages

Use imperative, scoped subjects:

```text
api: localise job payloads per request
adapters/h3: pass an explicit bitrate to save-video
docs: explain the 64-pixel alignment for LTX
```

Keep each commit buildable: `ruff`, `mypy` and `pytest` should pass at every
commit.

## Code style

- Line length 100, enforced by ruff.
- Full type annotations; `mypy --strict` must pass.
- Prefer explicit code over clever code. Comments explain *why*, especially
  where a line encodes a workaround for a backend bug.
- No new runtime dependency without a discussion in an issue first. The core
  dependency set is intentionally small (FastAPI, uvicorn, pydantic, psutil).

## Reporting bugs

Include:

- `siliconreel system` output;
- the job id and the log from `GET /api/v1/jobs/{id}/log`;
- the exact prompt, resolution, frame count and steps.

Never paste Hugging Face tokens or other credentials. SiliconReel never needs
them at runtime.

## License

By contributing you agree that your contribution is licensed under the MIT
License, as described in [LICENSE](LICENSE).

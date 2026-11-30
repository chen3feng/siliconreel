"""A minimal WebSocket client for ComfyUI progress messages.

ComfyUI reports execution progress over ``ws://<host>/ws?clientId=...``. The
part of RFC 6455 needed here is small — a client handshake, unmasked server
text frames, and masked pong replies — so it is implemented on the standard
library instead of adding a WebSocket dependency for one backend.

Only what the runner uses is implemented: text and binary frames, fragmentation,
ping/pong and close. No extensions, no client-side fragmentation.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
from collections.abc import Callable
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

ReadExact = Callable[[int], bytes]


def encode_client_frame(opcode: int, payload: bytes, mask_key: bytes | None = None) -> bytes:
    """Serialise one masked client-to-server frame.

    Clients must mask every frame; servers must not. ``mask_key`` is injectable
    so tests can assert exact bytes.
    """
    key = mask_key if mask_key is not None else os.urandom(4)
    if len(key) != 4:
        raise ValueError("mask key must be 4 bytes")
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 1 << 16:
        header.append(0x80 | 126)
        header += struct.pack("!H", length)
    else:
        header.append(0x80 | 127)
        header += struct.pack("!Q", length)
    header += key
    header += bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))
    return bytes(header)


def read_server_frame(read_exact: ReadExact) -> tuple[bool, int, bytes]:
    """Read one frame and return ``(fin, opcode, payload)``.

    Server frames are normally unmasked, but a masked frame is decoded anyway
    so a misbehaving proxy cannot wedge the parser.
    """
    head = read_exact(2)
    fin = bool(head[0] & 0x80)
    opcode = head[0] & 0x0F
    masked = bool(head[1] & 0x80)
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", read_exact(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", read_exact(8))[0]
    mask = read_exact(4) if masked else b""
    payload = read_exact(length) if length else b""
    if masked:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return fin, opcode, payload


class WebSocket:
    """A blocking client that yields decoded JSON messages.

    ``recv`` returns ``None`` when the socket is idle for ``timeout`` seconds;
    the runner uses that to poll ``/history`` in case a message was missed.
    """

    def __init__(self, url: str, *, timeout: float = 30.0) -> None:
        parts = urlsplit(url)
        if parts.scheme not in {"ws", "wss"}:
            raise ValueError(f"not a websocket URL: {url}")
        self._host = parts.hostname or "127.0.0.1"
        self._port = parts.port or (443 if parts.scheme == "wss" else 80)
        self._path = parts.path or "/"
        if parts.query:
            self._path += "?" + parts.query
        self._tls = parts.scheme == "wss"
        self._timeout = timeout
        self._socket: socket.socket | None = None
        self._buffer = b""

    def __enter__(self) -> WebSocket:
        self.connect()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def connect(self) -> None:
        """Open the socket and complete the HTTP upgrade handshake."""
        raw = socket.create_connection((self._host, self._port), timeout=self._timeout)
        if self._tls:
            raw = ssl.create_default_context().wrap_socket(raw, server_hostname=self._host)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {self._path} HTTP/1.1\r\n"
            f"Host: {self._host}:{self._port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        raw.sendall(request.encode("ascii"))

        response = b""
        while b"\r\n\r\n" not in response:
            chunk = raw.recv(4096)
            if not chunk:
                raw.close()
                raise ConnectionError("websocket handshake closed early")
            response += chunk
        head, _, rest = response.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status:
            raw.close()
            raise ConnectionError(f"websocket handshake failed: {status.decode('latin-1')}")
        # RFC 6455 defines the accept key as SHA-1; it is not a security hash.
        expected = base64.b64encode(
            hashlib.sha1((key + GUID).encode("ascii")).digest()  # noqa: S324
        )
        if expected not in head:
            raw.close()
            raise ConnectionError("websocket handshake: accept key mismatch")

        self._socket = raw
        self._buffer = rest

    def recv(self) -> dict[str, Any] | None:
        """Return the next JSON message, or ``None`` after an idle timeout."""
        fragments = b""
        message_opcode: int | None = None
        while True:
            try:
                fin, opcode, payload = read_server_frame(self._read_exact)
            except TimeoutError:
                return None

            if opcode == OP_PING:
                self._send(OP_PONG, payload)
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                raise ConnectionError("websocket closed by the server")
            if opcode in (OP_TEXT, OP_BINARY):
                message_opcode = opcode
                fragments = payload
            elif opcode == OP_CONTINUATION:
                fragments += payload
            else:
                continue

            if not fin:
                continue
            data, fragments = fragments, b""
            if message_opcode == OP_TEXT:
                decoded = json.loads(data.decode("utf-8", "replace"))
                return decoded if isinstance(decoded, dict) else {}
            # Binary frames carry preview images; the runner does not need them.
            return {}

    def close(self) -> None:
        """Send a close frame and release the socket."""
        if self._socket is None:
            return
        with suppress(OSError):
            self._send(OP_CLOSE, b"")
        self._socket.close()
        self._socket = None

    # ------------------------------------------------------------- internals

    def _read_exact(self, count: int) -> bytes:
        assert self._socket is not None
        while len(self._buffer) < count:
            chunk = self._socket.recv(max(4096, count - len(self._buffer)))
            if not chunk:
                raise ConnectionError("websocket closed while reading")
            self._buffer += chunk
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def _send(self, opcode: int, payload: bytes) -> None:
        assert self._socket is not None
        self._socket.sendall(encode_client_frame(opcode, payload))

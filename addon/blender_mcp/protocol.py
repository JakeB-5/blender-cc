"""LSP-style Content-Length framing for JSON-RPC 2.0.

Used by both the addon-side server and the mcp_server bridge.
stdlib-only so the module loads inside Blender's embedded Python.
"""

from __future__ import annotations

import json
from typing import Any


PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

APP_BPY_ERROR = -32000
APP_CONTEXT_ERROR = -32001
APP_TIMEOUT = -32002
APP_FORBIDDEN = -32003


class ProtocolError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def encode_message(msg: dict[str, Any]) -> bytes:
    body = json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


class FrameDecoder:
    """Buffered decoder for Content-Length framed JSON-RPC messages."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> None:
        self._buffer.extend(data)

    def decode_one(self) -> dict[str, Any] | None:
        sep = b"\r\n\r\n"
        idx = self._buffer.find(sep)
        if idx == -1:
            return None

        try:
            header_text = bytes(self._buffer[:idx]).decode("ascii")
        except UnicodeDecodeError as exc:
            raise ProtocolError(PARSE_ERROR, f"non-ASCII header bytes: {exc}") from exc

        length = _parse_content_length(header_text)
        body_start = idx + len(sep)
        body_end = body_start + length
        if len(self._buffer) < body_end:
            return None

        body = bytes(self._buffer[body_start:body_end])
        del self._buffer[:body_end]

        try:
            return json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProtocolError(PARSE_ERROR, f"malformed JSON body: {exc}") from exc


def _parse_content_length(header_text: str) -> int:
    for line in header_text.split("\r\n"):
        if not line:
            continue
        name, sep, value = line.partition(":")
        if not sep:
            continue
        if name.strip().lower() == "content-length":
            try:
                return int(value.strip())
            except ValueError as exc:
                raise ProtocolError(PARSE_ERROR, f"invalid Content-Length: {value!r}") from exc
    raise ProtocolError(PARSE_ERROR, "missing Content-Length header")


def error_response(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def success_response(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}

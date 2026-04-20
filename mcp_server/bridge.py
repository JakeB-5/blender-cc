"""TCP bridge from the MCP stdio server to the Blender socket server.

Handles connection retry, framed JSON-RPC send/receive, and error translation.

Protocol import note: during Phase 2 dev mode we reuse ``blender_mcp.protocol``
via PYTHONPATH=addon. Phase 4 (install path) will consolidate into a shared
module or vendor a copy inside ``mcp_server``.
"""

from __future__ import annotations

import itertools
import logging
import socket
import threading
import time
from typing import Any

from blender_mcp import protocol


log = logging.getLogger("mcp_server.bridge")


class BridgeError(Exception):
    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class Bridge:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 9876,
        connect_timeout: float = 2.0,
        request_timeout: float = 5.0,
    ) -> None:
        self._addr = (host, port)
        self._connect_timeout = connect_timeout
        self._request_timeout = request_timeout
        self._sock: socket.socket | None = None
        self._decoder = protocol.FrameDecoder()
        self._lock = threading.Lock()
        self._id_iter = itertools.count(1)

    def connect(self, max_attempts: int = 5, base_delay: float = 0.05) -> None:
        last_error: Exception | None = None
        for attempt in range(max_attempts):
            try:
                sock = socket.create_connection(self._addr, timeout=self._connect_timeout)
                sock.settimeout(self._request_timeout)
                self._sock = sock
                log.debug("bridge connected to %s on attempt %d", self._addr, attempt + 1)
                return
            except OSError as exc:
                last_error = exc
                time.sleep(base_delay * (2 ** attempt))
        raise ConnectionError(f"failed to connect to {self._addr[0]}:{self._addr[1]}: {last_error}")

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if self._sock is None:
            raise BridgeError("not connected")

        req_id = next(self._id_iter)
        request = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}

        with self._lock:
            try:
                self._sock.sendall(protocol.encode_message(request))
            except OSError as exc:
                raise BridgeError(f"send failed: {exc}", code=protocol.APP_BPY_ERROR) from exc
            response = self._read_one()

        if response.get("id") != req_id:
            raise BridgeError(
                f"mismatched response id: expected {req_id}, got {response.get('id')!r}"
            )
        if "error" in response:
            err = response["error"]
            raise BridgeError(
                f"[{err.get('code')}] {err.get('message')}", code=err.get("code")
            )
        return response.get("result")

    def _read_one(self) -> dict[str, Any]:
        assert self._sock is not None
        while True:
            try:
                msg = self._decoder.decode_one()
            except protocol.ProtocolError as err:
                raise BridgeError(f"protocol error: {err.message}", code=err.code) from err
            if msg is not None:
                return msg
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout as exc:
                raise BridgeError("request timeout", code=protocol.APP_TIMEOUT) from exc
            except OSError as exc:
                raise BridgeError(f"recv failed: {exc}", code=protocol.APP_BPY_ERROR) from exc
            if not chunk:
                raise BridgeError("connection closed before response", code=protocol.APP_BPY_ERROR)
            self._decoder.feed(chunk)

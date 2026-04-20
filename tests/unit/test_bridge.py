"""Phase 2 — bridge (TCP client) behavior tests."""

from __future__ import annotations

import socket
import threading
import time
from typing import Callable

import pytest

from blender_mcp import protocol
from mcp_server.bridge import Bridge, BridgeError


pytestmark = pytest.mark.phase2


def _start_fake_server(accept_cb: Callable[[socket.socket], None]) -> int:
    """Spin up a 1-accept localhost server. Returns the bound port."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    def run() -> None:
        try:
            conn, _ = listener.accept()
            with conn:
                accept_cb(conn)
        except OSError:
            pass
        finally:
            listener.close()

    threading.Thread(target=run, daemon=True).start()
    # tiny yield so accept() is pending before the client connects
    time.sleep(0.02)
    return port


def _respond_with(reply: dict) -> Callable[[socket.socket], None]:
    def handler(conn: socket.socket) -> None:
        decoder = protocol.FrameDecoder()
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                return
            decoder.feed(chunk)
            msg = decoder.decode_one()
            if msg is None:
                continue
            out = dict(reply)
            out["id"] = msg["id"]
            conn.sendall(protocol.encode_message(out))
            return
    return handler


class TestBridgeConnect:
    def test_retry_then_connection_error(self) -> None:
        # port 1 is reserved for root on most systems, connect will fail fast
        b = Bridge(host="127.0.0.1", port=1)
        with pytest.raises(ConnectionError):
            b.connect(max_attempts=2, base_delay=0.01)


class TestBridgeCall:
    def test_ping_roundtrip(self) -> None:
        port = _start_fake_server(
            _respond_with({"jsonrpc": "2.0", "result": {"pong": True, "echo": {"x": 1}}})
        )
        b = Bridge(host="127.0.0.1", port=port)
        b.connect()
        try:
            result = b.call("ping", {"x": 1})
            assert result == {"pong": True, "echo": {"x": 1}}
        finally:
            b.close()

    def test_server_error_maps_to_bridge_error(self) -> None:
        port = _start_fake_server(
            _respond_with({"jsonrpc": "2.0", "error": {"code": protocol.APP_BPY_ERROR, "message": "boom"}})
        )
        b = Bridge(host="127.0.0.1", port=port)
        b.connect()
        try:
            with pytest.raises(BridgeError, match=r"boom") as excinfo:
                b.call("ping")
            assert excinfo.value.code == protocol.APP_BPY_ERROR
        finally:
            b.close()


class TestBridgeFailure:
    def test_request_timeout_maps_to_app_timeout(self) -> None:
        # server accepts and never replies
        def silent(conn: socket.socket) -> None:
            # keep the connection alive without replying
            time.sleep(2.0)

        port = _start_fake_server(silent)
        b = Bridge(host="127.0.0.1", port=port, request_timeout=0.2)
        b.connect()
        try:
            with pytest.raises(BridgeError) as excinfo:
                b.call("ping")
            assert excinfo.value.code == protocol.APP_TIMEOUT
        finally:
            b.close()

    def test_fin_before_response_raises_bridge_error(self) -> None:
        def fin_after_recv(conn: socket.socket) -> None:
            conn.recv(4096)  # consume the request bytes
            conn.shutdown(socket.SHUT_RDWR)

        port = _start_fake_server(fin_after_recv)
        b = Bridge(host="127.0.0.1", port=port, request_timeout=1.0)
        b.connect()
        try:
            with pytest.raises(BridgeError) as excinfo:
                b.call("ping")
            # either APP_BPY_ERROR (closed) or APP_TIMEOUT (if recv blocks first)
            assert excinfo.value.code in (protocol.APP_BPY_ERROR, protocol.APP_TIMEOUT)
        finally:
            b.close()

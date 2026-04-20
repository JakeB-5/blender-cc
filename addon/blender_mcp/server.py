"""Blender-side socket server (Phase 2 skeleton).

Accepts Content-Length framed JSON-RPC messages and dispatches them to a
handler registry. bpy is imported best-effort so the module can be smoke
tested without Blender (`--headless`). Phase 3 layers the main-thread
dispatch queue and real bpy handlers on top of this.
"""

from __future__ import annotations

import argparse
import logging
import signal
import socket
import socketserver
import sys
import threading
import time
from typing import Any, Callable

try:
    import bpy  # type: ignore  # noqa: F401
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False

from . import protocol

log = logging.getLogger("blender_mcp.server")

Handler = Callable[[dict[str, Any]], Any]
_HANDLERS: dict[str, Handler] = {}


def register_handler(name: str, fn: Handler) -> None:
    _HANDLERS[name] = fn


def _ping(params: dict[str, Any]) -> dict[str, Any]:
    return {"pong": True, "echo": params}


register_handler("ping", _ping)


class _RequestHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock: socket.socket = self.request
        sock.settimeout(0.5)
        decoder = protocol.FrameDecoder()
        server: MCPTCPServer = self.server  # type: ignore[assignment]

        while not server.stop_event.is_set():
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            if not chunk:
                return

            decoder.feed(chunk)
            while True:
                try:
                    msg = decoder.decode_one()
                except protocol.ProtocolError as err:
                    _safe_send(sock, protocol.error_response(None, err.code, err.message))
                    return
                if msg is None:
                    break
                reply = _dispatch(msg)
                if reply is not None:
                    if not _safe_send(sock, reply):
                        return


def _dispatch(msg: dict[str, Any]) -> dict[str, Any] | None:
    req_id = msg.get("id")
    method = msg.get("method")
    if not isinstance(method, str):
        return protocol.error_response(req_id, protocol.INVALID_REQUEST, "missing 'method'")

    handler = _HANDLERS.get(method)
    if handler is None:
        return protocol.error_response(req_id, protocol.METHOD_NOT_FOUND, f"unknown method: {method}")

    params = msg.get("params") or {}
    try:
        result = handler(params)
    except Exception as exc:
        return protocol.error_response(
            req_id, protocol.APP_BPY_ERROR, f"{type(exc).__name__}: {exc}"
        )

    if req_id is None:
        return None  # notification
    return protocol.success_response(req_id, result)


def _safe_send(sock: socket.socket, msg: dict[str, Any]) -> bool:
    try:
        sock.sendall(protocol.encode_message(msg))
        return True
    except OSError:
        return False


class MCPTCPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int]) -> None:
        super().__init__(address, _RequestHandler)
        self.stop_event = threading.Event()

    def shutdown(self) -> None:
        self.stop_event.set()
        super().shutdown()


def serve(host: str = "127.0.0.1", port: int = 9876) -> MCPTCPServer:
    server = MCPTCPServer((host, port))
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="blender-mcp-server")
    thread.start()
    return server


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blender_mcp.server")
    parser.add_argument("--headless", action="store_true", help="Allow execution without bpy")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9876, help="TCP port (0 = OS-assigned)")
    args = parser.parse_args(argv)

    if not args.headless and not _BPY_AVAILABLE:
        print("bpy not available and --headless was not passed", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    server = serve(args.host, args.port)
    actual_port = server.server_address[1]
    print(f"listening port={actual_port}", flush=True)

    def _on_term(signum: int, _frame: object) -> None:
        log.info("received signal %d, shutting down", signum)
        server.stop_event.set()

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)

    try:
        while not server.stop_event.is_set():
            time.sleep(0.1)
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(_main())

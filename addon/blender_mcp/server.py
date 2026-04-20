"""Blender-side socket server with optional main-thread dispatch.

Two execution modes:

* ``main_thread_mode = False`` (default) — every handler runs synchronously on
  the receiving thread. Suitable for ``--headless`` smoke tests where the
  handlers are pure stdlib.
* ``main_thread_mode = True`` — receiving thread enqueues work; the Blender
  main thread drains via ``drain_dispatch_queue`` (registered as a
  ``bpy.app.timers`` callback by the addon). Required for any bpy handler.
"""

from __future__ import annotations

import argparse
import logging
import queue
import signal
import socket
import socketserver
import sys
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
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


def registered_handlers() -> list[str]:
    return sorted(_HANDLERS)


def _ping(params: dict[str, Any]) -> dict[str, Any]:
    return {"pong": True, "echo": params}


register_handler("ping", _ping)


class _DispatchItem:
    __slots__ = ("method", "params", "future")

    def __init__(self, method: str, params: dict[str, Any], future: Future) -> None:
        self.method = method
        self.params = params
        self.future = future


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
                reply = _dispatch(server, msg)
                if reply is not None:
                    if not _safe_send(sock, reply):
                        return


def _dispatch(server: "MCPTCPServer", msg: dict[str, Any]) -> dict[str, Any] | None:
    req_id = msg.get("id")
    method = msg.get("method")
    if not isinstance(method, str):
        return protocol.error_response(req_id, protocol.INVALID_REQUEST, "missing 'method'")

    if method not in _HANDLERS:
        return protocol.error_response(req_id, protocol.METHOD_NOT_FOUND, f"unknown method: {method}")

    params = msg.get("params") or {}

    try:
        if server.main_thread_mode:
            fut: Future = Future()
            server.dispatch_queue.put(_DispatchItem(method, params, fut))
            result = fut.result(timeout=server.request_timeout)
        else:
            result = _HANDLERS[method](params)
    except PermissionError as exc:
        return protocol.error_response(req_id, protocol.APP_FORBIDDEN, str(exc))
    except FutureTimeout:
        return protocol.error_response(req_id, protocol.APP_TIMEOUT, "main-thread dispatch timed out")
    except Exception as exc:
        return protocol.error_response(
            req_id, protocol.APP_BPY_ERROR, f"{type(exc).__name__}: {exc}"
        )

    if req_id is None:
        return None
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
        self.dispatch_queue: queue.Queue[_DispatchItem] = queue.Queue()
        self.main_thread_mode: bool = False
        self.request_timeout: float = 30.0

    def shutdown(self) -> None:
        self.stop_event.set()
        super().shutdown()
        # wake any waiter blocked on a dispatch Future
        while True:
            try:
                item = self.dispatch_queue.get_nowait()
            except queue.Empty:
                break
            if not item.future.done():
                item.future.set_exception(RuntimeError("server shutting down"))


def drain_dispatch_queue(server: MCPTCPServer) -> float:
    """Pop + execute every pending dispatch item.

    Must be called from the Blender main thread. Safe to register with
    ``bpy.app.timers.register(..., persistent=True)``; the return value is the
    next-tick delay in seconds.
    """
    while True:
        try:
            item = server.dispatch_queue.get_nowait()
        except queue.Empty:
            break
        try:
            handler = _HANDLERS.get(item.method)
            if handler is None:
                item.future.set_exception(KeyError(item.method))
            else:
                item.future.set_result(handler(item.params))
        except BaseException as exc:  # propagate everything to the waiter
            item.future.set_exception(exc)
    return 0.01


def serve(host: str = "127.0.0.1", port: int = 9876) -> MCPTCPServer:
    server = MCPTCPServer((host, port))
    thread = threading.Thread(
        target=server.serve_forever, daemon=True, name="blender-mcp-server"
    )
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

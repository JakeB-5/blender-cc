"""Blender MCP bridge add-on entry points."""

from __future__ import annotations

import atexit
import logging
import os
import socket as _socket
import time

from . import handlers  # noqa: F401 — import registers the handler table
from . import mcp_config
from . import runtime_state
from . import server


log = logging.getLogger("blender_mcp")

_DEFAULT_PORT = 9876
_SERVER_NAME = "blender-mcp"

_server_instance: server.MCPTCPServer | None = None
_injected_config: bool = False
_atexit_registered: bool = False


def _mcp_entry(port: int) -> dict[str, object]:
    return {
        "command": "python",
        "args": ["-m", "mcp_server", "--socket", f"127.0.0.1:{port}"],
    }


def _is_default_port_free() -> bool:
    with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as probe:
        probe.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", _DEFAULT_PORT))
            return True
        except OSError:
            return False


def _preflight_stale_recovery() -> None:
    """Clean up state left by a crashed prior run before starting fresh."""
    state = runtime_state.read()
    if state is None:
        return
    pid = state.get("pid")
    if isinstance(pid, int) and runtime_state.is_pid_alive(pid) and pid != os.getpid():
        raise RuntimeError(
            f"blender_mcp already running (pid={pid}); only one instance is supported in v1"
        )
    log.warning("removing stale runtime.json (pid=%s not alive)", pid)
    runtime_state.remove()
    # also sweep the mcp.json entry — if the prior run didn't unregister()
    try:
        mcp_config.remove(_SERVER_NAME)
    except Exception as exc:
        log.warning("stale mcp.json cleanup failed: %s", exc)


def register() -> None:
    """Blender calls this on enable. Starts the socket server and injects MCP config."""
    global _server_instance, _injected_config, _atexit_registered

    _preflight_stale_recovery()

    port_to_try = _DEFAULT_PORT if _is_default_port_free() else 0
    try:
        srv = server.serve(host="127.0.0.1", port=port_to_try)
    except OSError as exc:
        log.warning("fixed port %d failed (%s); falling back to OS-assigned", port_to_try, exc)
        srv = server.serve(host="127.0.0.1", port=0)

    _server_instance = srv
    port = srv.server_address[1]

    runtime_state.write(pid=os.getpid(), port=port, started_at=time.time())
    mcp_config.inject(_SERVER_NAME, _mcp_entry(port))
    _injected_config = True

    if not _atexit_registered:
        atexit.register(_shutdown_fallback)
        _atexit_registered = True

    # best-effort housekeeping
    try:
        mcp_config.prune_backups()
    except Exception as exc:
        log.debug("prune_backups: %s", exc)

    log.info("blender_mcp registered on port %d", port)


def unregister() -> None:
    """Blender calls this on disable / normal exit. Tears everything down."""
    global _server_instance, _injected_config, _atexit_registered

    if _server_instance is not None:
        srv = _server_instance
        _server_instance = None
        try:
            srv.shutdown()
        except Exception as exc:
            log.warning("server shutdown error: %s", exc)
        try:
            srv.server_close()
        except Exception as exc:
            log.warning("server close error: %s", exc)

    if _injected_config:
        _injected_config = False
        try:
            mcp_config.remove(_SERVER_NAME)
        except Exception as exc:
            log.warning("mcp.json remove error: %s", exc)

    try:
        runtime_state.remove()
    except Exception as exc:
        log.warning("runtime_state remove error: %s", exc)

    if _atexit_registered:
        atexit.unregister(_shutdown_fallback)
        _atexit_registered = False

    log.info("blender_mcp unregistered")


def _shutdown_fallback() -> None:
    """Last-resort cleanup for crash paths where unregister() was skipped."""
    if _server_instance is not None or _injected_config:
        log.warning("atexit fallback: unregister() was not called; cleaning up")
        unregister()

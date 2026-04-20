"""Blender MCP bridge add-on entry points."""

from __future__ import annotations

import atexit
import logging
import os
import socket as _socket
import time
from typing import Callable

try:
    import bpy  # type: ignore
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False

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
_timer_callback: Callable[[], float] | None = None


if _BPY_AVAILABLE:
    class BlenderMCPPreferences(bpy.types.AddonPreferences):
        bl_idname = __package__

        allow_execute_python: bpy.props.BoolProperty(  # type: ignore[valid-type]
            name="Allow execute_python",
            description=(
                "Enable the execute_python MCP tool. Also requires the "
                "BLENDER_MCP_ALLOW_EXEC=1 environment variable."
            ),
            default=False,
        )

        def draw(self, context: object) -> None:
            layout = self.layout
            layout.prop(self, "allow_execute_python")
            layout.label(
                text="execute_python also requires BLENDER_MCP_ALLOW_EXEC=1",
                icon="ERROR",
            )
else:
    BlenderMCPPreferences = None  # type: ignore[assignment]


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
    try:
        mcp_config.remove(_SERVER_NAME)
    except Exception as exc:
        log.warning("stale mcp.json cleanup failed: %s", exc)


def register() -> None:
    """Blender calls this on enable."""
    global _server_instance, _injected_config, _atexit_registered, _timer_callback

    # Must precede any runtime_state call: under the Extensions platform
    # __package__ resolves to something like "bl_ext.user_default.blender_mcp",
    # which is the form bpy.utils.extension_path_user expects.
    if __package__:
        runtime_state.configure(__package__)

    if _BPY_AVAILABLE and BlenderMCPPreferences is not None:
        try:
            bpy.utils.register_class(BlenderMCPPreferences)
        except ValueError:
            # already registered (double-enable); ignore
            pass

    _preflight_stale_recovery()

    port_to_try = _DEFAULT_PORT if _is_default_port_free() else 0
    try:
        srv = server.serve(host="127.0.0.1", port=port_to_try)
    except OSError as exc:
        log.warning("fixed port %d failed (%s); falling back to OS-assigned", port_to_try, exc)
        srv = server.serve(host="127.0.0.1", port=0)

    srv.main_thread_mode = _BPY_AVAILABLE
    _server_instance = srv

    if _BPY_AVAILABLE:
        _timer_callback = lambda: server.drain_dispatch_queue(srv)  # noqa: E731
        bpy.app.timers.register(_timer_callback, first_interval=0.01, persistent=True)

    port = srv.server_address[1]
    runtime_state.write(pid=os.getpid(), port=port, started_at=time.time())
    mcp_config.inject(_SERVER_NAME, _mcp_entry(port))
    _injected_config = True

    if not _atexit_registered:
        atexit.register(_shutdown_fallback)
        _atexit_registered = True

    try:
        mcp_config.prune_backups()
    except Exception as exc:
        log.debug("prune_backups: %s", exc)

    log.info("blender_mcp registered on port %d", port)


def unregister() -> None:
    """Blender calls this on disable / normal exit."""
    global _server_instance, _injected_config, _atexit_registered, _timer_callback

    if _BPY_AVAILABLE and _timer_callback is not None:
        try:
            if bpy.app.timers.is_registered(_timer_callback):
                bpy.app.timers.unregister(_timer_callback)
        except Exception as exc:
            log.warning("timer unregister error: %s", exc)
        _timer_callback = None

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

    if _BPY_AVAILABLE and BlenderMCPPreferences is not None:
        try:
            bpy.utils.unregister_class(BlenderMCPPreferences)
        except (RuntimeError, ValueError):
            # not registered or class already unregistered — ignore
            pass

    log.info("blender_mcp unregistered")


def _shutdown_fallback() -> None:
    if _server_instance is not None or _injected_config:
        log.warning("atexit fallback: unregister() was not called; cleaning up")
        unregister()

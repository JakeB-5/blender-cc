"""Opt-in ``execute_python`` handler — double-gated for safety.

Disabled by default. Permits execution only when BOTH:
  * the addon preference ``allow_execute_python`` is set to True, AND
  * the environment variable ``BLENDER_MCP_ALLOW_EXEC=1`` is present.

Every successful invocation emits a WARNING-level log line.
"""

from __future__ import annotations

import io
import logging
import os
from contextlib import redirect_stdout
from typing import Any

try:
    import bpy  # type: ignore
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False

from ..server import register_handler

log = logging.getLogger("blender_mcp.handlers.execute")

_ADDON_KEY_CANDIDATES = (
    "blender_mcp",
    "bl_ext.user_default.blender_mcp",
)


def _is_pref_enabled() -> bool:
    if not _BPY_AVAILABLE:
        return False
    try:
        addons = bpy.context.preferences.addons
    except Exception:
        return False
    for key in _ADDON_KEY_CANDIDATES:
        entry = addons.get(key)
        if entry is None:
            continue
        prefs = getattr(entry, "preferences", None)
        if prefs is None:
            continue
        if bool(getattr(prefs, "allow_execute_python", False)):
            return True
    return False


def _is_env_enabled() -> bool:
    return os.environ.get("BLENDER_MCP_ALLOW_EXEC", "") == "1"


def execute_python(params: dict[str, Any]) -> dict[str, Any]:
    code = params.get("code")
    if not isinstance(code, str):
        raise ValueError("'code' must be a string")

    if not _is_pref_enabled():
        raise PermissionError(
            "execute_python disabled: addon preference 'allow_execute_python' is False"
        )
    if not _is_env_enabled():
        raise PermissionError(
            "execute_python disabled: BLENDER_MCP_ALLOW_EXEC environment variable is not 1"
        )

    log.warning("execute_python invoked (len=%d chars)", len(code))

    buf = io.StringIO()
    globals_ns: dict[str, Any] = {"bpy": bpy} if _BPY_AVAILABLE else {}
    locals_ns: dict[str, Any] = {}
    try:
        with redirect_stdout(buf):
            exec(compile(code, "<mcp_execute_python>", "exec"), globals_ns, locals_ns)
    except Exception as exc:
        return {
            "stdout": buf.getvalue(),
            "result": None,
            "error": f"{type(exc).__name__}: {exc}",
        }

    return {
        "stdout": buf.getvalue(),
        "result": locals_ns.get("_"),
    }


register_handler("execute_python", execute_python)

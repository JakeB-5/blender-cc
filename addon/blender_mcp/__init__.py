"""Blender MCP bridge add-on — Phase 1 scaffold.

Full lifecycle (socket server, MCP config injection, handler dispatch) is
wired up in Phase 2/3. This module provides empty register/unregister entry
points so Blender can enable the add-on and reach the atexit fallback.
"""

from __future__ import annotations

import atexit


def register() -> None:
    atexit.register(_shutdown_fallback)


def unregister() -> None:
    atexit.unregister(_shutdown_fallback)


def _shutdown_fallback() -> None:
    # Phase 3 will restore ~/.claude/mcp.json and remove runtime.json here
    # when unregister() is skipped (e.g., Blender crash, atexit-only path).
    pass

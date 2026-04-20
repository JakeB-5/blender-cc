"""Runtime metadata (pid/port/started_at) persistence.

Uses ``bpy.utils.extension_path_user`` when bpy is available so the file
survives extension upgrades. Falls back to a tempdir for unit tests run
outside Blender. Tests override the location with BLENDER_MCP_RUNTIME_DIR.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

try:
    import bpy  # type: ignore
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False


_PACKAGE = "blender_mcp"
_FILENAME = "runtime.json"
_resolved_package: str | None = None


def configure(package: str) -> None:
    """Set the extension module path used by ``bpy.utils.extension_path_user``.

    The addon's ``register()`` must call this with ``__package__`` before any
    read/write so the Extensions platform resolves to the correct per-user
    directory (e.g. ``bl_ext.user_default.blender_mcp`` rather than the short
    ``blender_mcp`` form, which Blender rejects with "does not name an extension").
    """
    global _resolved_package
    _resolved_package = package


def _resolve_path() -> Path:
    override = os.environ.get("BLENDER_MCP_RUNTIME_DIR")
    if override:
        return Path(override) / _FILENAME
    if _BPY_AVAILABLE:
        pkg = _resolved_package or _PACKAGE
        try:
            # Important: extension_path_user treats `path` as a subpath to create
            # as a directory when create=True, so passing the filename here would
            # leave a directory named "runtime.json" behind. Resolve only the
            # extension dir and append the filename ourselves.
            ext_dir = Path(bpy.utils.extension_path_user(pkg, path="", create=True))
            return ext_dir / _FILENAME
        except (RuntimeError, ValueError, TypeError):
            # Fall through — unknown extension id or API drift; use tempdir fallback.
            pass
    return Path(tempfile.gettempdir()) / f"blender_mcp_{_FILENAME}"


def write(pid: int, port: int, started_at: float) -> Path:
    path = _resolve_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump({"pid": pid, "port": port, "started_at": started_at}, f)
        f.write("\n")
    os.replace(tmp, path)
    return path


def read() -> dict[str, Any] | None:
    path = _resolve_path()
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def remove() -> bool:
    path = _resolve_path()
    if not path.exists():
        return False
    try:
        path.unlink()
        return True
    except OSError:
        return False


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # process exists but we can't signal it (different user)
        return True
    except OSError:
        return False
    return True

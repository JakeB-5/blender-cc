"""Atomic inject/remove of ~/.claude/mcp.json entries with backup + crash safety.

Pure stdlib so unit tests run outside Blender. Tests override the target path
via the BLENDER_MCP_CONFIG_PATH environment variable.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any


def default_config_path() -> Path:
    override = os.environ.get("BLENDER_MCP_CONFIG_PATH")
    if override:
        return Path(override)
    return Path.home() / ".claude" / "mcp.json"


def inject(
    server_name: str,
    entry: dict[str, Any],
    config_path: Path | None = None,
) -> Path | None:
    """Insert or replace ``mcpServers[server_name]``.

    Atomic: writes to a tmp sibling then os.replaces. Returns the backup path
    when an existing file was rotated to ``<name>.bak.<epoch>``, else None.
    """
    path = config_path or default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        data = _read_json(path)
        backup: Path | None = _backup(path)
    else:
        data = {}
        backup = None

    servers = data.setdefault("mcpServers", {})
    servers[server_name] = entry

    _atomic_write(path, data)
    return backup


def remove(
    server_name: str,
    config_path: Path | None = None,
) -> bool:
    """Delete ``mcpServers[server_name]``. Returns True when an entry was removed."""
    path = config_path or default_config_path()
    if not path.exists():
        return False

    data = _read_json(path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or server_name not in servers:
        return False

    del servers[server_name]
    _atomic_write(path, data)
    return True


def prune_backups(
    config_path: Path | None = None,
    max_age_seconds: int = 7 * 86400,
) -> list[Path]:
    """Remove mcp.json.bak.<epoch> siblings older than ``max_age_seconds``.

    Default retention is 7 days per PLAN.md §2.4.
    """
    path = config_path or default_config_path()
    parent = path.parent
    if not parent.exists():
        return []

    prefix = path.name + ".bak."
    now = time.time()
    removed: list[Path] = []
    for child in parent.iterdir():
        if not child.name.startswith(prefix):
            continue
        try:
            epoch = int(child.name[len(prefix):])
        except ValueError:
            continue
        if now - epoch > max_age_seconds:
            try:
                child.unlink()
                removed.append(child)
            except OSError:
                pass
    return removed


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _backup(path: Path) -> Path:
    epoch = int(time.time())
    backup = path.with_name(path.name + f".bak.{epoch}")
    shutil.copy2(path, backup)
    return backup


def _atomic_write(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

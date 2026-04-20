"""Verify the Extensions-platform enable/disable flow succeeds.

Exercises ``bpy.ops.preferences.addon_enable`` against the symlinked install
in ``<Blender>/extensions/user_default/blender_mcp`` (created by
``scripts/install_addon.sh``). Fails if the register()/configure() wiring
breaks the extension_path_user path resolution.

Run via:
    blender --background --python tests/integration/phase4_enable.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


_TMP = Path(tempfile.mkdtemp(prefix="blender_mcp_phase4_enable_"))
_CONFIG = _TMP / "mcp.json"
os.environ["BLENDER_MCP_CONFIG_PATH"] = str(_CONFIG)
# Deliberately DO NOT set BLENDER_MCP_RUNTIME_DIR — we want to exercise
# bpy.utils.extension_path_user via runtime_state.configure(__package__).

import bpy


MODULE = "bl_ext.user_default.blender_mcp"


def main() -> int:
    try:
        bpy.ops.preferences.addon_enable(module=MODULE)
    except Exception as exc:
        print(f"FAIL: addon_enable raised: {type(exc).__name__}: {exc}", flush=True)
        return 1

    # runtime.json should now live under the per-user extension path
    runtime_path = Path(bpy.utils.extension_path_user(MODULE, path="runtime.json", create=False))
    if not runtime_path.exists():
        print(f"FAIL: runtime.json missing at {runtime_path}", flush=True)
        return 1
    print(f"OK: runtime.json at {runtime_path}", flush=True)

    if not _CONFIG.exists():
        print(f"FAIL: mcp.json missing at {_CONFIG}", flush=True)
        return 1
    import json
    data = json.loads(_CONFIG.read_text())
    if "blender-mcp" not in data.get("mcpServers", {}):
        print(f"FAIL: blender-mcp not in mcp.json: {data}", flush=True)
        return 1
    print("OK: mcp.json entry present", flush=True)

    try:
        bpy.ops.preferences.addon_disable(module=MODULE)
    except Exception as exc:
        print(f"FAIL: addon_disable raised: {type(exc).__name__}: {exc}", flush=True)
        return 1

    if runtime_path.exists():
        print(f"FAIL: runtime.json still present after disable: {runtime_path}", flush=True)
        return 1
    print("OK: runtime.json cleaned up", flush=True)

    print("ALL PASS", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

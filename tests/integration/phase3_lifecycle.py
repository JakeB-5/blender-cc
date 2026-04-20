"""Phase 3 lifecycle + handler integration test.

Run via:
    blender --background --python tests/integration/phase3_lifecycle.py

Exits 0 on success, 1 on failure. Stdout is a checklist so the failure site
is obvious when run headless.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


# ---- test isolation: temp dirs before importing the addon ----
_TMP_ROOT = Path(tempfile.mkdtemp(prefix="blender_mcp_phase3_"))
_CONFIG_PATH = _TMP_ROOT / "mcp.json"
_RUNTIME_DIR = _TMP_ROOT / "runtime"
_RUNTIME_DIR.mkdir()

os.environ["BLENDER_MCP_CONFIG_PATH"] = str(_CONFIG_PATH)
os.environ["BLENDER_MCP_RUNTIME_DIR"] = str(_RUNTIME_DIR)

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "addon"))

import bpy  # type: ignore

import blender_mcp
from blender_mcp import runtime_state
from blender_mcp.handlers import primitives, scene, transform


_failures: list[str] = []


def _check(cond: bool, msg: str) -> None:
    tag = "OK  " if cond else "FAIL"
    print(f"  [{tag}] {msg}", flush=True)
    if not cond:
        _failures.append(msg)


def _dead_pid() -> int:
    last = -1
    for _ in range(10):
        proc = subprocess.Popen(["/usr/bin/true"])
        proc.wait()
        last = proc.pid
        if not runtime_state.is_pid_alive(last):
            return last
    raise RuntimeError(f"could not obtain a dead pid (last={last})")


def _section(title: str) -> None:
    print(f"\n---- {title} ----", flush=True)


def main() -> int:
    print(f"phase3_lifecycle: tmp={_TMP_ROOT}", flush=True)

    # ---- lifecycle: register() ----
    _section("register() wiring")
    blender_mcp.register()

    _check(_CONFIG_PATH.exists(), "mcp.json created after register()")
    config = json.loads(_CONFIG_PATH.read_text())
    _check("blender-mcp" in config.get("mcpServers", {}), "blender-mcp entry injected")

    state = runtime_state.read()
    _check(state is not None, "runtime.json created")
    if state is not None:
        _check(state.get("pid") == os.getpid(), "runtime.json pid matches current process")
        _check(isinstance(state.get("port"), int) and state["port"] > 0, "runtime.json has a valid port")

    # ---- handlers ----
    _section("handlers")
    objs = scene.list_objects({})
    _check(any(o["name"] == "Cube" for o in objs), "list_objects returns the default Cube")

    created = primitives.create_primitive(
        {"type": "cube", "location": [5, 0, 0], "name": "MCP_Cube"}
    )
    _check(created["name"] == "MCP_Cube", "create_primitive returned MCP_Cube")
    _check("MCP_Cube" in bpy.data.objects, "MCP_Cube exists in bpy.data.objects")
    mcp_cube = bpy.data.objects["MCP_Cube"]
    _check(
        [round(v, 6) for v in mcp_cube.location] == [5.0, 0.0, 0.0],
        f"MCP_Cube location is [5,0,0] (got {list(mcp_cube.location)})",
    )

    transform.transform_object({"name": "MCP_Cube", "translate": [1, 0, 0]})
    _check(
        abs(mcp_cube.location.x - 6.0) < 1e-6,
        f"MCP_Cube translated to x=6 (got {mcp_cube.location.x})",
    )

    info = scene.get_object({"name": "MCP_Cube"})
    _check(info["type"] == "MESH", "get_object reports MESH type")
    _check(info.get("vertices") == 8, f"get_object reports 8 vertices (got {info.get('vertices')})")

    sel = scene.select_object({"name": "MCP_Cube", "exclusive": True})
    _check(
        sel["selected"] == ["MCP_Cube"],
        f"select_object exclusive → only MCP_Cube (got {sel['selected']!r})",
    )

    scene.delete_object({"name": "MCP_Cube"})
    _check("MCP_Cube" not in bpy.data.objects, "MCP_Cube removed after delete_object")

    # create_vertex
    v1 = primitives.create_vertex({"location": [1, 2, 3], "mesh_name": "MCP_Verts"})
    _check(v1["mesh_name"] == "MCP_Verts" and v1["vertex_index"] == 0, "create_vertex new mesh")
    v2 = primitives.create_vertex({"location": [4, 5, 6], "mesh_name": "MCP_Verts"})
    _check(v2["vertex_index"] == 1, "create_vertex appended to existing mesh")
    scene.delete_object({"name": "MCP_Verts"})

    # transform_object missing object → KeyError
    missing_raised = False
    try:
        transform.transform_object({"name": "NoSuchObject", "translate": [0, 0, 0]})
    except KeyError:
        missing_raised = True
    _check(missing_raised, "transform_object on missing name raises KeyError")

    # ---- lifecycle: unregister() ----
    _section("unregister() wiring")
    blender_mcp.unregister()

    config_after = json.loads(_CONFIG_PATH.read_text())
    _check(
        "blender-mcp" not in config_after.get("mcpServers", {}),
        "blender-mcp entry removed after unregister()",
    )
    _check(runtime_state.read() is None, "runtime.json deleted after unregister()")

    # ---- crash recovery: stale pid ----
    _section("stale-pid recovery")
    stale = _dead_pid()
    runtime_state.write(pid=stale, port=9999, started_at=time.time())
    _check(runtime_state.read() is not None, "stale runtime.json written")

    blender_mcp.register()
    after_state = runtime_state.read()
    _check(after_state is not None, "runtime.json re-created after stale-recovery register()")
    if after_state is not None:
        _check(
            after_state["pid"] == os.getpid(),
            f"register() took over after stale cleanup (pid={after_state['pid']})",
        )
    blender_mcp.unregister()

    # ---- final report ----
    if _failures:
        print(f"\nFAIL: {len(_failures)} check(s)", flush=True)
        for f in _failures:
            print(f"  - {f}", flush=True)
        return 1
    print("\nALL PASS", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

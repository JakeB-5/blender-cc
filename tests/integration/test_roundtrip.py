"""Phase 4 — end-to-end MCP ↔ bridge ↔ socket ↔ bpy roundtrip.

Spawns Blender in background mode running our addon daemon, then drives
every v1 tool through the ``mcp_server.bridge.Bridge`` client.

Skipped automatically when no Blender binary is found (CI); runs when
Blender 4.2+ is installed locally.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from blender_mcp import protocol
from mcp_server.bridge import Bridge, BridgeError


pytestmark = pytest.mark.phase4


_REPO_ROOT = Path(__file__).resolve().parents[2]
_DAEMON_SCRIPT = Path(__file__).resolve().parent / "_blender_daemon.py"


def _locate_blender() -> str | None:
    env = os.environ.get("BLENDER_BIN")
    if env and Path(env).exists():
        return env
    candidates = [
        "/Applications/Blender.app/Contents/MacOS/Blender",
        str(Path.home() / "Applications" / "Blender.app" / "Contents" / "MacOS" / "Blender"),
        shutil.which("blender"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


BLENDER_BIN = _locate_blender()


@pytest.fixture(scope="module")
def blender_daemon(tmp_path_factory: pytest.TempPathFactory):
    if BLENDER_BIN is None:
        pytest.skip("Blender executable not found (set BLENDER_BIN to override)")

    tmp_root = tmp_path_factory.mktemp("roundtrip")
    config_path = tmp_root / "mcp.json"
    runtime_dir = tmp_root / "runtime"
    runtime_dir.mkdir()

    env = os.environ.copy()
    env["BLENDER_MCP_CONFIG_PATH"] = str(config_path)
    env["BLENDER_MCP_RUNTIME_DIR"] = str(runtime_dir)
    # deliberately unset — test the default-denied path for execute_python
    env.pop("BLENDER_MCP_ALLOW_EXEC", None)

    proc = subprocess.Popen(
        [BLENDER_BIN, "--background", "--python", str(_DAEMON_SCRIPT)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=str(_REPO_ROOT),
        text=True,
    )

    port: int | None = None
    deadline = time.time() + 60.0
    captured: list[str] = []
    try:
        while time.time() < deadline:
            assert proc.stdout is not None
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                continue
            captured.append(line)
            if "daemon listening port=" in line:
                port = int(line.split("daemon listening port=")[1].strip())
                break
        if port is None:
            proc.kill()
            remaining = proc.stdout.read() if proc.stdout else ""
            pytest.fail(f"daemon never reported port. output:\n{''.join(captured)}{remaining}")

        # ready — hand control to the test
        yield {
            "port": port,
            "config_path": config_path,
            "runtime_dir": runtime_dir,
            "proc": proc,
            "captured": captured,
        }
    finally:
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


@pytest.fixture
def bridge(blender_daemon: dict) -> Bridge:
    b = Bridge(host="127.0.0.1", port=blender_daemon["port"], request_timeout=30.0)
    b.connect()
    yield b
    b.close()


class TestLifecycleSideEffects:
    def test_daemon_wrote_runtime_and_config(self, blender_daemon: dict) -> None:
        config = json.loads(blender_daemon["config_path"].read_text())
        assert "blender-mcp" in config["mcpServers"]
        assert blender_daemon["port"] > 0
        runtime_file = blender_daemon["runtime_dir"] / "runtime.json"
        assert runtime_file.exists()
        state = json.loads(runtime_file.read_text())
        assert state["port"] == blender_daemon["port"]


class TestHappyPath:
    def test_sequence_create_list_get_transform_select_delete(self, bridge: Bridge) -> None:
        # ping sanity
        pong = bridge.call("ping", {"hello": "world"})
        assert pong["pong"] is True

        # create
        created = bridge.call(
            "create_primitive",
            {"type": "cube", "location": [7, 0, 0], "name": "RT_Cube"},
        )
        assert created["name"] == "RT_Cube"
        assert created["location"] == [7.0, 0.0, 0.0]

        # list
        objs = bridge.call("list_objects", {})
        names = {o["name"] for o in objs}
        assert "RT_Cube" in names
        assert "Cube" in names  # default scene cube still there

        # filter
        filtered = bridge.call("list_objects", {"filter": "RT_"})
        assert [o["name"] for o in filtered] == ["RT_Cube"]

        # get
        info = bridge.call("get_object", {"name": "RT_Cube"})
        assert info["type"] == "MESH"
        assert info["vertices"] == 8

        # transform (delta)
        bridge.call("transform_object", {"name": "RT_Cube", "translate": [1, 2, 3]})
        after = bridge.call("get_object", {"name": "RT_Cube"})
        assert [round(v, 6) for v in after["location"]] == [8.0, 2.0, 3.0]

        # transform (absolute)
        bridge.call(
            "transform_object",
            {"name": "RT_Cube", "translate": [0, 0, 0], "absolute": True},
        )
        after2 = bridge.call("get_object", {"name": "RT_Cube"})
        assert [round(v, 6) for v in after2["location"]] == [0.0, 0.0, 0.0]

        # select exclusive
        sel = bridge.call("select_object", {"name": "RT_Cube", "exclusive": True})
        assert sel["selected"] == ["RT_Cube"]

        # delete
        bridge.call("delete_object", {"name": "RT_Cube"})
        objs_after = bridge.call("list_objects", {})
        assert "RT_Cube" not in {o["name"] for o in objs_after}


class TestVertexTool:
    def test_create_vertex_new_then_append(self, bridge: Bridge) -> None:
        v1 = bridge.call("create_vertex", {"location": [1, 2, 3], "mesh_name": "RT_Verts"})
        assert v1["mesh_name"] == "RT_Verts" and v1["vertex_index"] == 0

        v2 = bridge.call("create_vertex", {"location": [4, 5, 6], "mesh_name": "RT_Verts"})
        assert v2["vertex_index"] == 1

        info = bridge.call("get_object", {"name": "RT_Verts"})
        assert info["vertices"] == 2

        bridge.call("delete_object", {"name": "RT_Verts"})


class TestErrorMapping:
    def test_unknown_method_returns_method_not_found(self, bridge: Bridge) -> None:
        with pytest.raises(BridgeError) as excinfo:
            bridge.call("definitely_not_a_real_tool", {})
        assert excinfo.value.code == protocol.METHOD_NOT_FOUND

    def test_missing_object_maps_to_bpy_error(self, bridge: Bridge) -> None:
        with pytest.raises(BridgeError) as excinfo:
            bridge.call("get_object", {"name": "NoSuchObjectXyz"})
        assert excinfo.value.code == protocol.APP_BPY_ERROR
        assert "KeyError" in str(excinfo.value)

    def test_delete_missing_object_maps_to_bpy_error(self, bridge: Bridge) -> None:
        with pytest.raises(BridgeError) as excinfo:
            bridge.call("delete_object", {"name": "Nothing"})
        assert excinfo.value.code == protocol.APP_BPY_ERROR


class TestExecutePythonGate:
    def test_disabled_by_default(self, bridge: Bridge) -> None:
        # Both the preference AND the env var default to unset → forbidden.
        with pytest.raises(BridgeError) as excinfo:
            bridge.call("execute_python", {"code": "print('noop')"})
        assert excinfo.value.code == protocol.APP_FORBIDDEN

"""Phase 3 — mcp_config injection/removal + runtime_state persistence tests."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from blender_mcp import mcp_config, runtime_state


pytestmark = pytest.mark.phase3


SAMPLE_ENTRY = {
    "command": "python",
    "args": ["-m", "mcp_server", "--socket", "127.0.0.1:9876"],
}


@pytest.fixture
def tmp_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "nested" / "mcp.json"
    monkeypatch.setenv("BLENDER_MCP_CONFIG_PATH", str(path))
    return path


@pytest.fixture
def tmp_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    monkeypatch.setenv("BLENDER_MCP_RUNTIME_DIR", str(runtime_dir))
    return runtime_dir / "runtime.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestInject:
    def test_inject_into_missing_file_creates_parent(self, tmp_config: Path) -> None:
        assert not tmp_config.exists()
        mcp_config.inject("blender-mcp", SAMPLE_ENTRY)
        assert tmp_config.exists()
        data = json.loads(tmp_config.read_text())
        assert data["mcpServers"]["blender-mcp"] == SAMPLE_ENTRY

    def test_inject_preserves_unrelated_keys(self, tmp_config: Path) -> None:
        tmp_config.parent.mkdir(parents=True, exist_ok=True)
        tmp_config.write_text(json.dumps({
            "mcpServers": {"other": {"command": "foo", "args": []}},
            "someOtherKey": 42,
        }))
        mcp_config.inject("blender-mcp", SAMPLE_ENTRY)
        data = json.loads(tmp_config.read_text())
        assert data["mcpServers"]["blender-mcp"] == SAMPLE_ENTRY
        assert data["mcpServers"]["other"] == {"command": "foo", "args": []}
        assert data["someOtherKey"] == 42

    def test_inject_creates_backup_when_file_exists(self, tmp_config: Path) -> None:
        tmp_config.parent.mkdir(parents=True, exist_ok=True)
        original = '{"mcpServers": {}}'
        tmp_config.write_text(original)
        backup = mcp_config.inject("blender-mcp", SAMPLE_ENTRY)
        assert backup is not None and backup.exists()
        assert backup.read_text() == original

    def test_inject_no_backup_when_file_missing(self, tmp_config: Path) -> None:
        assert not tmp_config.exists()
        backup = mcp_config.inject("blender-mcp", SAMPLE_ENTRY)
        assert backup is None


class TestRemove:
    def test_remove_deletes_entry_only(self, tmp_config: Path) -> None:
        tmp_config.parent.mkdir(parents=True, exist_ok=True)
        tmp_config.write_text(json.dumps({
            "mcpServers": {"other": {"command": "foo"}, "blender-mcp": SAMPLE_ENTRY},
        }))
        assert mcp_config.remove("blender-mcp") is True
        data = json.loads(tmp_config.read_text())
        assert "blender-mcp" not in data["mcpServers"]
        assert data["mcpServers"]["other"] == {"command": "foo"}

    def test_remove_returns_false_when_missing_entry(self, tmp_config: Path) -> None:
        tmp_config.parent.mkdir(parents=True, exist_ok=True)
        tmp_config.write_text('{"mcpServers": {}}')
        assert mcp_config.remove("blender-mcp") is False

    def test_remove_noop_when_file_missing(self, tmp_config: Path) -> None:
        assert mcp_config.remove("blender-mcp") is False


class TestRoundtrip:
    def test_inject_then_remove_restores_bytes(self, tmp_config: Path) -> None:
        tmp_config.parent.mkdir(parents=True, exist_ok=True)
        original = {
            "mcpServers": {"other": {"command": "foo", "args": []}},
            "k": 1,
        }
        # Match the indent/newline style our writer produces so the hash is stable
        original_bytes = json.dumps(original, indent=2, ensure_ascii=False) + "\n"
        tmp_config.write_text(original_bytes)
        before_hash = _sha256(tmp_config)

        mcp_config.inject("blender-mcp", SAMPLE_ENTRY)
        mcp_config.remove("blender-mcp")

        after_hash = _sha256(tmp_config)
        assert after_hash == before_hash, (
            f"roundtrip changed file content:\n"
            f"before: {original_bytes!r}\n"
            f"after:  {tmp_config.read_text()!r}"
        )


class TestAtomicity:
    def test_no_tmp_file_leftover(self, tmp_config: Path) -> None:
        mcp_config.inject("blender-mcp", SAMPLE_ENTRY)
        siblings = list(tmp_config.parent.iterdir())
        leftover_tmp = [s for s in siblings if ".tmp." in s.name]
        assert leftover_tmp == [], f"leftover tmp files: {leftover_tmp}"


class TestPruneBackups:
    def test_prune_removes_old_but_keeps_fresh(
        self, tmp_config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tmp_config.parent.mkdir(parents=True, exist_ok=True)
        fresh = tmp_config.with_name(tmp_config.name + f".bak.{int(time.time())}")
        stale_epoch = int(time.time()) - 10 * 86400  # 10 days ago
        stale = tmp_config.with_name(tmp_config.name + f".bak.{stale_epoch}")
        fresh.write_text("fresh")
        stale.write_text("stale")

        removed = mcp_config.prune_backups()
        assert stale in removed
        assert fresh not in removed
        assert fresh.exists()
        assert not stale.exists()


class TestRuntimeState:
    def test_write_read_roundtrip(self, tmp_runtime: Path) -> None:
        now = time.time()
        runtime_state.write(pid=12345, port=9876, started_at=now)
        state = runtime_state.read()
        assert state is not None
        assert state["pid"] == 12345
        assert state["port"] == 9876
        assert state["started_at"] == pytest.approx(now, abs=1e-6)

    def test_read_missing_returns_none(self, tmp_runtime: Path) -> None:
        assert runtime_state.read() is None

    def test_remove_idempotent(self, tmp_runtime: Path) -> None:
        assert runtime_state.remove() is False
        runtime_state.write(pid=1, port=2, started_at=3.0)
        assert runtime_state.remove() is True
        assert runtime_state.remove() is False

    def test_is_pid_alive_self(self) -> None:
        assert runtime_state.is_pid_alive(os.getpid()) is True

    def test_is_pid_alive_zero_and_negative(self) -> None:
        assert runtime_state.is_pid_alive(0) is False
        assert runtime_state.is_pid_alive(-1) is False

    def test_is_pid_alive_dead_subprocess(self) -> None:
        # Spawn a short-lived child, wait for it, then expect its PID to be dead.
        # Retry a few times in case the PID is immediately recycled (rare).
        last_pid = -1
        for _ in range(5):
            proc = subprocess.Popen(["/usr/bin/true"])
            proc.wait()
            last_pid = proc.pid
            if not runtime_state.is_pid_alive(last_pid):
                return
        pytest.skip(f"could not obtain a reliably dead pid on this system (last={last_pid})")

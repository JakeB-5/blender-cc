"""Blender-side daemon bootstrap for Phase 4 roundtrip tests.

Run via:
    blender --background --python tests/integration/_blender_daemon.py

Registers the addon, prints ``listening port=<port>`` to stdout, and then
manually drains the main-thread dispatch queue in a loop. Exits on SIGTERM.

Parent (pytest) passes tempdir overrides via environment variables:
  BLENDER_MCP_CONFIG_PATH, BLENDER_MCP_RUNTIME_DIR.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
from pathlib import Path


_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "addon"))

import blender_mcp
from blender_mcp import server as server_mod


_stop = threading.Event()


def _on_signal(signum: int, _frame: object) -> None:
    print(f"daemon: received signal {signum}", flush=True)
    _stop.set()


def main() -> int:
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    blender_mcp.register()
    srv = blender_mcp._server_instance
    if srv is None:
        print("daemon: register() did not yield a server instance", flush=True)
        return 1

    print(f"daemon listening port={srv.server_address[1]}", flush=True)

    try:
        while not _stop.is_set():
            server_mod.drain_dispatch_queue(srv)
            time.sleep(0.01)
    finally:
        blender_mcp.unregister()
        print("daemon: unregistered", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

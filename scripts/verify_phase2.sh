#!/usr/bin/env bash
#
# Phase 2 integration smoke test: boot the addon socket server in --headless
# mode, run mcp_server --smoke to exercise 10 ping round-trips, then shut down.
# Runs without Blender and without the mcp SDK installed.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export PYTHONPATH="$ROOT/addon:$ROOT${PYTHONPATH:+:$PYTHONPATH}"

PYTHON_BIN="${PYTHON_BIN:-python3}"

PORT_FILE="$(mktemp)"
SERVER_PID=""

cleanup() {
    if [[ -n "$SERVER_PID" ]]; then
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
    rm -f "$PORT_FILE"
}
trap cleanup EXIT

"$PYTHON_BIN" -m blender_mcp.server --headless --port 0 > "$PORT_FILE" 2>&1 &
SERVER_PID=$!

# wait up to ~5s for the "listening port=N" line
for _ in $(seq 1 50); do
    if grep -q "listening port=" "$PORT_FILE" 2>/dev/null; then
        break
    fi
    sleep 0.1
done

if ! grep -q "listening port=" "$PORT_FILE"; then
    echo "server did not report listening port within 5s:" >&2
    cat "$PORT_FILE" >&2
    exit 1
fi

PORT="$(awk -F= '/listening port=/ {print $2; exit}' "$PORT_FILE")"
echo "addon server pid=$SERVER_PID port=$PORT"

start_ns="$(date +%s%N 2>/dev/null || echo 0)"
if ! "$PYTHON_BIN" -m mcp_server --socket "127.0.0.1:$PORT" --smoke; then
    echo "mcp_server --smoke failed" >&2
    exit 1
fi
end_ns="$(date +%s%N 2>/dev/null || echo 0)"

if [[ "$start_ns" != 0 && "$end_ns" != 0 ]]; then
    elapsed_ms=$(( (end_ns - start_ns) / 1000000 ))
    echo "10-ping wall time: ${elapsed_ms}ms"
fi

echo "phase2 smoke: OK"

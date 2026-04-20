#!/usr/bin/env bash
#
# Install the blender_mcp addon into Blender's user extensions directory
# by creating a symbolic link from addon/blender_mcp/ into:
#   ~/Library/Application Support/Blender/<version>/extensions/user_default/blender_mcp
#
# Overrides:
#   BLENDER_MCP_INSTALL_PATH  — full target path (skips auto-detection)
#   BLENDER_VERSION           — override version detection, e.g. "5.1"
#
# Idempotent: re-running replaces the symlink in place. Refuses to overwrite
# a real directory so user-modified installs are never clobbered.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/addon/blender_mcp"

if [[ ! -d "$SRC" ]]; then
    echo "source addon directory not found: $SRC" >&2
    exit 1
fi

detect_version() {
    local bin=""
    for candidate in \
        "/Applications/Blender.app/Contents/MacOS/Blender" \
        "$HOME/Applications/Blender.app/Contents/MacOS/Blender" \
        "$(command -v blender 2>/dev/null || true)"; do
        if [[ -n "$candidate" && -x "$candidate" ]]; then
            bin="$candidate"
            break
        fi
    done
    if [[ -z "$bin" ]]; then
        echo "ERROR: Blender executable not found; set BLENDER_MCP_INSTALL_PATH manually" >&2
        exit 1
    fi
    "$bin" --version 2>/dev/null | awk 'NR==1 {print $2}' | awk -F. '{printf "%s.%s", $1, $2}'
}

VERSION="${BLENDER_VERSION:-$(detect_version)}"
case "$(uname -s)" in
    Darwin) base="$HOME/Library/Application Support/Blender/$VERSION" ;;
    Linux)  base="$HOME/.config/blender/$VERSION" ;;
    *)      echo "unsupported OS $(uname -s)" >&2; exit 1 ;;
esac

TARGET="${BLENDER_MCP_INSTALL_PATH:-$base/extensions/user_default/blender_mcp}"
TARGET_PARENT="$(dirname "$TARGET")"

mkdir -p "$TARGET_PARENT"

if [[ -L "$TARGET" ]]; then
    echo "replacing existing symlink at $TARGET"
    rm "$TARGET"
elif [[ -e "$TARGET" ]]; then
    echo "ERROR: $TARGET exists and is not a symlink; refusing to overwrite" >&2
    exit 1
fi

ln -s "$SRC" "$TARGET"
echo "installed: $TARGET -> $SRC"
echo "Blender $VERSION: enable 'Blender MCP Bridge' from Preferences → Add-ons / Extensions"

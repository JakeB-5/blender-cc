#!/usr/bin/env bash
#
# Reverse of install_addon.sh: removes the symlink the installer created.
# Refuses to delete real files/directories so a user's own install is safe.

set -euo pipefail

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

if [[ -L "$TARGET" ]]; then
    rm "$TARGET"
    echo "removed symlink: $TARGET"
elif [[ -e "$TARGET" ]]; then
    echo "ERROR: $TARGET exists but is not a symlink; will not delete" >&2
    exit 1
else
    echo "no install found at: $TARGET"
fi

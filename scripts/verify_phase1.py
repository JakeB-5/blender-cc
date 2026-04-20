#!/usr/bin/env python3
"""Phase 1 verification: structural + metadata checks.

Exits 0 on success, 1 on any failure. Uses only the standard library so
it runs against Blender's embedded interpreter or a bare system Python.
"""

from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


class CheckError(Exception):
    pass


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise CheckError(msg)


def verify_tree() -> None:
    expected = [
        "pyproject.toml",
        ".gitignore",
        ".python-version",
        "addon/blender_mcp/blender_manifest.toml",
        "addon/blender_mcp/__init__.py",
        "scripts/verify_phase1.py",
    ]
    for rel in expected:
        _require((ROOT / rel).exists(), f"missing: {rel}")


def verify_manifest() -> None:
    path = ROOT / "addon" / "blender_mcp" / "blender_manifest.toml"
    with path.open("rb") as f:
        data = tomllib.load(f)

    required = [
        "schema_version",
        "id",
        "name",
        "version",
        "type",
        "blender_version_min",
        "maintainer",
        "license",
    ]
    for key in required:
        _require(key in data, f"manifest missing key: {key}")

    _require(
        data["schema_version"] == "1.0.0",
        f"schema_version must be '1.0.0', got {data['schema_version']!r}",
    )
    _require(
        data["type"] == "add-on",
        f"type must be 'add-on', got {data['type']!r}",
    )

    version_parts = tuple(int(p) for p in str(data["blender_version_min"]).split("."))
    _require(
        version_parts >= (4, 2, 0),
        f"blender_version_min must be >= 4.2.0, got {data['blender_version_min']!r}",
    )


def verify_addon_init() -> None:
    path = ROOT / "addon" / "blender_mcp" / "__init__.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    defined = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }
    _require("register" in defined, "register() is not defined in addon/blender_mcp/__init__.py")
    _require("unregister" in defined, "unregister() is not defined in addon/blender_mcp/__init__.py")


def verify_pyproject() -> None:
    path = ROOT / "pyproject.toml"
    with path.open("rb") as f:
        data = tomllib.load(f)

    project = data.get("project", {})
    _require("dependencies" in project, "pyproject.toml [project] missing dependencies")

    deps = project["dependencies"]
    has_mcp = any(_dep_name(d) == "mcp" for d in deps)
    _require(has_mcp, "pyproject.toml dependencies must include 'mcp'")

    rp = project.get("requires-python", "")
    _require(
        ">=3.11" in rp and "<3.12" in rp,
        f"requires-python must constrain to 3.11 (got {rp!r})",
    )


def verify_python_version() -> None:
    path = ROOT / ".python-version"
    content = path.read_text(encoding="utf-8").strip()
    _require(content == "3.11", f".python-version must be '3.11', got {content!r}")


def _dep_name(spec: str) -> str:
    s = spec.strip()
    for sep in ("<=", ">=", "==", "!=", "~=", "<", ">", " ", "[", ";"):
        idx = s.find(sep)
        if idx != -1:
            s = s[:idx]
    return s.strip()


CHECKS = [
    ("directory tree", verify_tree),
    ("blender_manifest.toml", verify_manifest),
    ("addon __init__.py", verify_addon_init),
    ("pyproject.toml", verify_pyproject),
    (".python-version", verify_python_version),
]


def main() -> int:
    failures: list[str] = []
    for name, fn in CHECKS:
        try:
            fn()
        except CheckError as exc:
            print(f"  FAIL  {name}: {exc}")
            failures.append(name)
        except Exception as exc:  # pragma: no cover — surface unexpected errors clearly
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
            failures.append(name)
        else:
            print(f"  OK    {name}")

    if failures:
        print(f"\nFAILED: {len(failures)} check(s) — {', '.join(failures)}")
        return 1

    print(f"\nALL PASS ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

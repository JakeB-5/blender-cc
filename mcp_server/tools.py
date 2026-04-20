"""MCP tool schemas for the v1 Blender surface.

Tool names map 1:1 to Blender-side handler method names so ``bridge.call(name,
arguments)`` is the only dispatch step needed.
"""

from __future__ import annotations

from typing import Any


_VEC3 = {
    "type": "array",
    "items": {"type": "number"},
    "minItems": 3,
    "maxItems": 3,
}


def build_tools() -> list[dict[str, Any]]:
    """Return the tool definitions list consumed by the MCP SDK."""
    return [
        {
            "name": "list_objects",
            "description": "List objects in the current Blender scene (name, type, location).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "filter": {
                        "type": "string",
                        "description": "Substring filter on object name.",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "get_object",
            "description": "Fetch detailed info for one object (type, transform, vertices, bbox).",
            "inputSchema": {
                "type": "object",
                "required": ["name"],
                "properties": {"name": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        {
            "name": "create_primitive",
            "description": "Create a mesh primitive (cube/sphere/cylinder/plane) at a location.",
            "inputSchema": {
                "type": "object",
                "required": ["type"],
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": ["cube", "sphere", "cylinder", "plane"],
                    },
                    "location": _VEC3,
                    "size": {"type": "number", "minimum": 0.0},
                    "name": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "create_vertex",
            "description": "Add a single vertex. Creates a new mesh or appends to an existing one.",
            "inputSchema": {
                "type": "object",
                "required": ["location"],
                "properties": {
                    "location": _VEC3,
                    "mesh_name": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "transform_object",
            "description": "Translate/rotate/scale an object. Delta by default; pass absolute:true to set explicitly.",
            "inputSchema": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string"},
                    "translate": _VEC3,
                    "rotate": _VEC3,
                    "scale": _VEC3,
                    "absolute": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "select_object",
            "description": "Select an object. exclusive:true deselects everything else first.",
            "inputSchema": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string"},
                    "exclusive": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "delete_object",
            "description": "Delete an object (and its mesh datablock when no longer referenced).",
            "inputSchema": {
                "type": "object",
                "required": ["name"],
                "properties": {"name": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        {
            "name": "execute_python",
            "description": (
                "Execute arbitrary Python code inside Blender. DISABLED by default; "
                "requires the addon preference AND BLENDER_MCP_ALLOW_EXEC=1."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["code"],
                "properties": {"code": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    ]


def tool_names() -> list[str]:
    return [t["name"] for t in build_tools()]

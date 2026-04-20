"""create_primitive + create_vertex handlers.

Uses ``bmesh.ops`` to build geometry directly rather than ``bpy.ops.mesh.*``;
this avoids the viewport context dance and works identically in background
(--background) and interactive Blender sessions.
"""

from __future__ import annotations

from typing import Any

try:
    import bpy  # type: ignore
    import bmesh  # type: ignore
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False

from ..server import register_handler


def _require_bpy() -> None:
    if not _BPY_AVAILABLE:
        raise RuntimeError("bpy not available — handler requires Blender")


def create_primitive(params: dict[str, Any]) -> dict[str, Any]:
    _require_bpy()
    kind = params["type"]
    location = list(params.get("location", [0.0, 0.0, 0.0]))
    size = float(params.get("size", 1.0))
    name = params.get("name") or f"MCP_{kind}"

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    try:
        if kind == "cube":
            bmesh.ops.create_cube(bm, size=size * 2.0)
        elif kind == "sphere":
            bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=size)
        elif kind == "cylinder":
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                segments=32,
                radius1=size,
                radius2=size,
                depth=size * 2.0,
            )
        elif kind == "plane":
            bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=size)
        else:
            raise ValueError(f"unsupported primitive type: {kind!r}")
        bm.to_mesh(mesh)
    finally:
        bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.collection.objects.link(obj)
    return {"name": obj.name, "location": list(obj.location)}


def create_vertex(params: dict[str, Any]) -> dict[str, Any]:
    _require_bpy()
    location = list(params["location"])
    mesh_name = params.get("mesh_name")

    if mesh_name and mesh_name in bpy.data.objects:
        obj = bpy.data.objects[mesh_name]
        if obj.type != "MESH":
            raise ValueError(f"object {mesh_name!r} is not a mesh ({obj.type})")
        mesh = obj.data
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bm.verts.new(location)
            bm.verts.ensure_lookup_table()
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()
        return {"mesh_name": obj.name, "vertex_index": len(mesh.vertices) - 1}

    new_name = mesh_name or "MCP_Vertex"
    mesh = bpy.data.meshes.new(new_name)
    bm = bmesh.new()
    try:
        bm.verts.new(location)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new(new_name, mesh)
    bpy.context.collection.objects.link(obj)
    return {"mesh_name": obj.name, "vertex_index": 0}


register_handler("create_primitive", create_primitive)
register_handler("create_vertex", create_vertex)

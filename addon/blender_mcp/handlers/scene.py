"""list_objects, get_object, select_object, delete_object handlers."""

from __future__ import annotations

from typing import Any

try:
    import bpy  # type: ignore
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False

from ..server import register_handler


def _require_bpy() -> None:
    if not _BPY_AVAILABLE:
        raise RuntimeError("bpy not available — handler requires Blender")


def list_objects(params: dict[str, Any]) -> list[dict[str, Any]]:
    _require_bpy()
    filter_ = params.get("filter")
    items: list[dict[str, Any]] = []
    for obj in bpy.data.objects:
        if filter_ and filter_ not in obj.name:
            continue
        items.append({
            "name": obj.name,
            "type": obj.type,
            "location": list(obj.location),
        })
    return items


def get_object(params: dict[str, Any]) -> dict[str, Any]:
    _require_bpy()
    name = params["name"]
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError(f"object not found: {name!r}")

    result: dict[str, Any] = {
        "name": obj.name,
        "type": obj.type,
        "location": list(obj.location),
        "rotation_euler": list(obj.rotation_euler),
        "scale": list(obj.scale),
    }
    if obj.type == "MESH" and obj.data is not None:
        result["vertices"] = len(obj.data.vertices)
        result["bbox"] = [list(v) for v in obj.bound_box]
    return result


def select_object(params: dict[str, Any]) -> dict[str, Any]:
    _require_bpy()
    name = params["name"]
    exclusive = bool(params.get("exclusive", False))
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError(f"object not found: {name!r}")

    if exclusive:
        for other in bpy.data.objects:
            try:
                other.select_set(False)
            except RuntimeError:
                pass
    try:
        obj.select_set(True)
    except RuntimeError as exc:
        raise RuntimeError(f"select failed (no active view layer?): {exc}") from exc

    selected: list[str] = []
    for other in bpy.data.objects:
        try:
            if other.select_get():
                selected.append(other.name)
        except RuntimeError:
            pass
    return {"selected": selected}


def delete_object(params: dict[str, Any]) -> dict[str, Any]:
    _require_bpy()
    name = params["name"]
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError(f"object not found: {name!r}")

    orphan_mesh = obj.data if obj.type == "MESH" else None
    bpy.data.objects.remove(obj, do_unlink=True)
    if orphan_mesh is not None and orphan_mesh.users == 0:
        bpy.data.meshes.remove(orphan_mesh)

    return {"deleted": True, "name": name}


register_handler("list_objects", list_objects)
register_handler("get_object", get_object)
register_handler("select_object", select_object)
register_handler("delete_object", delete_object)

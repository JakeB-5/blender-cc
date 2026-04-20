"""transform_object handler.

v1 applies translate/rotate/scale as deltas (additive for translate+rotate,
multiplicative for scale). An ``absolute`` flag can opt into absolute set
semantics per axis group.
"""

from __future__ import annotations

from typing import Any

try:
    import bpy  # type: ignore
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False

from ..server import register_handler


def transform_object(params: dict[str, Any]) -> dict[str, Any]:
    if not _BPY_AVAILABLE:
        raise RuntimeError("bpy not available — handler requires Blender")

    name = params["name"]
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise KeyError(f"object not found: {name!r}")

    absolute = bool(params.get("absolute", False))

    if "translate" in params:
        tx, ty, tz = (float(v) for v in params["translate"])
        if absolute:
            obj.location = (tx, ty, tz)
        else:
            obj.location = (
                obj.location.x + tx,
                obj.location.y + ty,
                obj.location.z + tz,
            )

    if "rotate" in params:
        rx, ry, rz = (float(v) for v in params["rotate"])
        if absolute:
            obj.rotation_euler = (rx, ry, rz)
        else:
            obj.rotation_euler = (
                obj.rotation_euler.x + rx,
                obj.rotation_euler.y + ry,
                obj.rotation_euler.z + rz,
            )

    if "scale" in params:
        sx, sy, sz = (float(v) for v in params["scale"])
        if absolute:
            obj.scale = (sx, sy, sz)
        else:
            obj.scale = (
                obj.scale.x * sx,
                obj.scale.y * sy,
                obj.scale.z * sz,
            )

    return {
        "name": obj.name,
        "location": list(obj.location),
        "rotation_euler": list(obj.rotation_euler),
        "scale": list(obj.scale),
    }


register_handler("transform_object", transform_object)

"""Context override helpers for ``bpy.ops`` calls that require a viewport.

Our Phase 3 handlers avoid ``bpy.ops`` by going through ``bmesh.ops`` + direct
``bpy.data`` mutation, so ``viewport_context()`` is currently unused in the
built-in handler set. It is provided for future handlers and for
``execute_python`` payloads that want to invoke viewport-bound operators.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

try:
    import bpy  # type: ignore
    _BPY_AVAILABLE = True
except ImportError:
    _BPY_AVAILABLE = False


@contextmanager
def viewport_context() -> Iterator[bool]:
    """Yield True inside a VIEW_3D area/region override when one exists.

    In background mode there is no VIEW_3D, so the context is a no-op and the
    generator yields False. Callers can decide whether to proceed or raise.
    """
    if not _BPY_AVAILABLE:
        yield False
        return

    area = None
    region = None
    window_manager = getattr(bpy.context, "window_manager", None)
    if window_manager is not None:
        for window in window_manager.windows:
            for candidate_area in window.screen.areas:
                if candidate_area.type != "VIEW_3D":
                    continue
                for candidate_region in candidate_area.regions:
                    if candidate_region.type == "WINDOW":
                        area = candidate_area
                        region = candidate_region
                        break
                if area is not None:
                    break
            if area is not None:
                break

    if area is None or region is None:
        yield False
        return

    with bpy.context.temp_override(area=area, region=region):
        yield True

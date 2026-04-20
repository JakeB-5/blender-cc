"""Handler registry aggregator.

Importing this package registers every handler defined in the sibling
submodules with ``blender_mcp.server`` via ``register_handler``.
"""

from . import primitives  # noqa: F401 — import for side-effects (register_handler)
from . import scene  # noqa: F401
from . import transform  # noqa: F401
from . import execute  # noqa: F401

"""Entry point for `python -m mcp_server`."""

from __future__ import annotations

import sys

from mcp_server.main import main


if __name__ == "__main__":
    sys.exit(main())

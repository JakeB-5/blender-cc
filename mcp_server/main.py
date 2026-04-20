"""MCP stdio server that proxies tool calls to the Blender socket bridge.

Connects a bridge to the Blender-side socket server and exposes the v1 tool
surface (list_objects, get_object, create_primitive, create_vertex,
transform_object, select_object, delete_object, execute_python) via the
official ``mcp`` SDK's stdio transport.

``--smoke`` runs 10 ping round-trips without importing the mcp SDK and is
used by ``scripts/verify_phase2.sh``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any

from mcp_server.bridge import Bridge, BridgeError
from mcp_server import tools as tools_module


log = logging.getLogger("mcp_server.main")


async def _run_stdio_server(bridge: Bridge) -> None:
    # Imports deferred so --smoke works without the mcp SDK installed.
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import TextContent, Tool

    server: Server = Server("blender-mcp")

    tool_defs = tools_module.build_tools()
    tool_names = {t["name"] for t in tool_defs}

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [Tool(**t) for t in tool_defs]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        if name not in tool_names:
            return [TextContent(type="text", text=f"unknown tool: {name}")]
        try:
            result = bridge.call(name, arguments or {})
        except BridgeError as exc:
            return [TextContent(type="text", text=f"bridge error: {exc}")]
        text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
        return [TextContent(type="text", text=text)]

    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def _run_smoke(bridge: Bridge, iterations: int = 10) -> int:
    for i in range(iterations):
        try:
            result = bridge.call("ping", {"i": i})
        except BridgeError as exc:
            print(f"smoke fail at iter {i}: {exc}", file=sys.stderr)
            return 1
        if not isinstance(result, dict) or not result.get("pong"):
            print(f"smoke fail at iter {i}: unexpected result {result!r}", file=sys.stderr)
            return 1
    print(f"smoke ok: {iterations} pings", flush=True)
    return 0


def _parse_socket(arg: str) -> tuple[str, int]:
    host, sep, port_str = arg.partition(":")
    if not sep or not port_str:
        raise argparse.ArgumentTypeError(f"expected host:port, got {arg!r}")
    try:
        return host, int(port_str)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid port in {arg!r}") from exc


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="mcp_server")
    parser.add_argument(
        "--socket",
        default="127.0.0.1:9876",
        help="Blender socket address host:port (default 127.0.0.1:9876)",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Connect, run 10 ping round-trips, exit (skip MCP stdio loop)",
    )
    parser.add_argument(
        "--smoke-iterations",
        type=int,
        default=10,
        help="Iteration count for --smoke mode",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    host, port = _parse_socket(args.socket)
    bridge = Bridge(host=host, port=port)
    try:
        bridge.connect()
    except ConnectionError as exc:
        print(f"bridge connect failed: {exc}", file=sys.stderr)
        return 1

    try:
        if args.smoke:
            return _run_smoke(bridge, iterations=args.smoke_iterations)
        asyncio.run(_run_stdio_server(bridge))
        return 0
    finally:
        bridge.close()


if __name__ == "__main__":
    sys.exit(main())

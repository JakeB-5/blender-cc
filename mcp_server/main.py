"""MCP stdio server that proxies tool calls to the Blender socket bridge.

Phase 2 scope:
  * connect the bridge (required for every mode)
  * ``--smoke`` performs 10 ping round-trips without touching the mcp SDK
  * default mode runs the official mcp SDK stdio server exposing a ``ping`` tool

Richer tool surface (create_primitive, transform_object, …) lands in Phase 4
once Phase 3 has wired up bpy handlers on the addon side.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from typing import Any

from mcp_server.bridge import Bridge, BridgeError


log = logging.getLogger("mcp_server.main")


async def _run_stdio_server(bridge: Bridge) -> None:
    # Imports deferred so --smoke works without the mcp SDK installed.
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import TextContent, Tool

    server: Server = Server("blender-mcp")

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(
                name="ping",
                description="Round-trip health check against the Blender bridge.",
                inputSchema={"type": "object", "properties": {}, "additionalProperties": True},
            ),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        if name != "ping":
            return [TextContent(type="text", text=f"unknown tool: {name}")]
        try:
            result = bridge.call("ping", arguments)
        except BridgeError as exc:
            return [TextContent(type="text", text=f"bridge error: {exc}")]
        return [TextContent(type="text", text=str(result))]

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

"""MCP server entry point (stdio)."""
from __future__ import annotations

from fastmcp import FastMCP

from .client import DeviceRegistry
from .config import load_config
from .tools import monitor

INSTRUCTIONS = """\
MCP server for managing and monitoring FortiGate firewalls via the FortiOS
REST API.

Current phase: read-only (system status, interfaces, routing, firewall
policies, address/service objects, VPN, session table). The 'device'
parameter refers to a device name in the config — it may be omitted when
only one device is registered. To register a new device, run
`fortigate-mcp-bootstrap` in a terminal.
"""


def create_server() -> FastMCP:
    config = load_config()
    registry = DeviceRegistry(config)
    mcp = FastMCP("fortigate-mcp", instructions=INSTRUCTIONS)
    monitor.register(mcp, registry)
    return mcp


def main() -> None:
    create_server().run()


if __name__ == "__main__":
    main()

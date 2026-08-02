"""Phase 1 — read-only tools: status, monitoring, and configuration reads."""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ..client import DeviceRegistry, FortiOSError

DeviceParam = Annotated[
    str | None,
    Field(description="Device name from the config. May be omitted when only one device is configured."),
]
VdomParam = Annotated[
    str | None,
    Field(description="Target VDOM. Omit to use the device/api-user default."),
]

POLICY_LIST_FORMAT = (
    "policyid|name|srcintf|dstintf|srcaddr|dstaddr|service|action|status|"
    "schedule|nat|logtraffic|comments"
)


def register(mcp, registry: DeviceRegistry) -> None:
    @mcp.tool
    async def get_system_status(device: DeviceParam = None) -> dict[str, Any]:
        """General FortiGate status: hostname, model, FortiOS version, serial,
        HA mode, plus current CPU/memory/session usage."""
        client = registry.get(device)
        status = await client.monitor("system/status")
        try:
            usage = await client.monitor(
                "system/resource/usage", interval="1-min",
                resource="cpu,mem,session",
            )
        except FortiOSError as e:
            usage = {"error": str(e)}
        return {
            "fortios_version": await client.get_version_string(),
            "status": status,
            "resource_usage": usage,
        }

    @mcp.tool
    async def list_interfaces(
        device: DeviceParam = None, vdom: VdomParam = None
    ) -> Any:
        """List interfaces with link status, IP, speed, and traffic counters."""
        client = registry.get(device)
        return await client.monitor(
            "system/interface", vdom=vdom,
            include_vlan="true", include_aggregate="true",
        )

    @mcp.tool
    async def get_routing_table(
        device: DeviceParam = None, vdom: VdomParam = None
    ) -> Any:
        """Active IPv4 routing table (connected, static, OSPF, BGP, etc.)."""
        client = registry.get(device)
        return await client.monitor("router/ipv4", vdom=vdom)

    @mcp.tool
    async def list_firewall_policies(
        device: DeviceParam = None,
        vdom: VdomParam = None,
        include_hit_counts: Annotated[
            bool, Field(description="Include per-policy hit count & bytes from the monitor API.")
        ] = False,
    ) -> Any:
        """List firewall policies (compact fields). List order = rule evaluation order."""
        client = registry.get(device)
        policies = await client.cmdb_get(
            "firewall/policy", vdom=vdom, format=POLICY_LIST_FORMAT
        )
        if include_hit_counts and isinstance(policies, list):
            try:
                stats = await client.monitor("firewall/policy", vdom=vdom)
                by_id = {s.get("policyid"): s for s in stats if isinstance(s, dict)}
                for p in policies:
                    s = by_id.get(p.get("policyid"), {})
                    p["hit_count"] = s.get("hit_count")
                    p["bytes"] = s.get("bytes")
                    p["last_used"] = s.get("last_used")
            except FortiOSError as e:
                return {"policies": policies, "hit_count_error": str(e)}
        return policies

    @mcp.tool
    async def get_firewall_policy(
        policy_id: Annotated[int, Field(description="policyid of the target policy.")],
        device: DeviceParam = None,
        vdom: VdomParam = None,
    ) -> Any:
        """Full detail of a single firewall policy (all cmdb fields)."""
        client = registry.get(device)
        return await client.cmdb_get(f"firewall/policy/{policy_id}", vdom=vdom)

    @mcp.tool
    async def list_address_objects(
        device: DeviceParam = None, vdom: VdomParam = None
    ) -> Any:
        """List address objects (subnet, fqdn, iprange, geography)."""
        client = registry.get(device)
        return await client.cmdb_get(
            "firewall/address", vdom=vdom,
            format="name|type|subnet|fqdn|start-ip|end-ip|country|comment",
        )

    @mcp.tool
    async def list_services(
        device: DeviceParam = None, vdom: VdomParam = None
    ) -> Any:
        """List custom service objects (protocol and port ranges)."""
        client = registry.get(device)
        return await client.cmdb_get(
            "firewall.service/custom", vdom=vdom,
            format="name|protocol|tcp-portrange|udp-portrange|comment",
        )

    @mcp.tool
    async def get_vpn_status(
        device: DeviceParam = None, vdom: VdomParam = None
    ) -> dict[str, Any]:
        """VPN status: IPsec tunnels (up/down, traffic) and active SSL-VPN sessions."""
        client = registry.get(device)
        result: dict[str, Any] = {}
        try:
            result["ipsec"] = await client.monitor("vpn/ipsec", vdom=vdom)
        except FortiOSError as e:
            result["ipsec"] = {"error": str(e)}
        try:
            result["ssl_vpn"] = await client.monitor("vpn/ssl", vdom=vdom)
        except FortiOSError as e:
            result["ssl_vpn"] = {"error": str(e)}
        return result

    @mcp.tool
    async def search_sessions(
        device: DeviceParam = None,
        vdom: VdomParam = None,
        source_ip: Annotated[str | None, Field(description="Filter by source IP.")] = None,
        destination_ip: Annotated[str | None, Field(description="Filter by destination IP.")] = None,
        destination_port: Annotated[int | None, Field(description="Filter by destination port.")] = None,
        count: Annotated[int, Field(description="Maximum number of sessions returned.", ge=1, le=1000)] = 50,
    ) -> Any:
        """Search the active session table with source/destination/port filters."""
        client = registry.get(device)
        return await client.monitor(
            "firewall/session", vdom=vdom,
            ip_version="ipv4", count=count, summary="true",
            srcaddr=source_ip, dstaddr=destination_ip, dstport=destination_port,
        )

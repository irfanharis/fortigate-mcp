"""FortiOS REST API client + device registry."""
from __future__ import annotations

import httpx

from .config import Config, DeviceConfig
from . import quirks


class FortiOSError(Exception):
    """Error from the FortiGate, with the message made human-readable."""


class FortiGateClient:
    def __init__(self, cfg: DeviceConfig):
        self.cfg = cfg
        self.version: quirks.Version | None = None
        self._http = httpx.AsyncClient(
            base_url=f"https://{cfg.host}:{cfg.port}/api/v2/",
            headers={
                "Authorization": f"Bearer {cfg.token}",
                "Accept": "application/json",
            },
            verify=cfg.verify_ssl,
            timeout=30.0,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------
    async def _request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        json: dict | None = None,
        vdom: str | None = None,
    ) -> dict:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        vdom = vdom or self.cfg.vdom
        if vdom:
            params["vdom"] = vdom

        try:
            resp = await self._http.request(method, path, params=params, json=json)
        except httpx.ConnectError as e:
            raise FortiOSError(
                f"Cannot connect to {self.cfg.host}:{self.cfg.port} — check "
                f"host/port and make sure HTTPS admin access is enabled ({e})"
            ) from e
        except httpx.TimeoutException as e:
            raise FortiOSError(f"Timeout connecting to {self.cfg.host}:{self.cfg.port}") from e

        if resp.status_code == 401:
            raise FortiOSError(
                "401 Unauthorized: the API token is wrong/expired, or this "
                "machine's IP is not in the api-user's trusthost list."
            )
        if resp.status_code == 403:
            raise FortiOSError(
                "403 Forbidden: the api-user's access profile lacks "
                f"permission for '{path}'."
            )
        if resp.status_code == 404:
            raise FortiOSError(
                f"404: endpoint '{path}' not found — it may not exist on this "
                "FortiOS version, or the vdom name is wrong."
            )
        if resp.status_code >= 400:
            raise FortiOSError(f"HTTP {resp.status_code} from '{path}': {resp.text[:500]}")

        data = resp.json()

        # The FortiOS envelope always carries the version — capture it once.
        if self.version is None and isinstance(data, dict) and data.get("version"):
            ver = quirks.parse_version(str(data["version"]))
            if ver:
                quirks.check_supported(ver)
                self.version = ver

        return data

    # ------------------------------------------------------------------
    async def monitor(self, path: str, vdom: str | None = None, **params):
        data = await self._request("GET", f"monitor/{path}", params=params, vdom=vdom)
        return data.get("results", data) if isinstance(data, dict) else data

    async def cmdb_get(self, path: str, vdom: str | None = None, **params):
        data = await self._request("GET", f"cmdb/{path}", params=params, vdom=vdom)
        return data.get("results", data) if isinstance(data, dict) else data

    async def get_version_string(self) -> str:
        if self.version is None:
            await self._request("GET", "monitor/system/status")
        if self.version is None:
            return "unknown"
        return ".".join(map(str, self.version))


class DeviceRegistry:
    """Creates and caches one client per device defined in the config."""

    def __init__(self, config: Config):
        self.config = config
        self._clients: dict[str, FortiGateClient] = {}

    def get(self, name: str | None = None) -> FortiGateClient:
        devices = self.config.devices
        if not devices:
            raise FortiOSError(
                "No devices configured. Run 'fortigate-mcp-bootstrap' for "
                "initial setup, or copy config.example.yaml to config.yaml."
            )
        if name is None:
            if len(devices) == 1:
                name = next(iter(devices))
            else:
                raise FortiOSError(
                    "More than one device is configured — pass the 'device' "
                    f"parameter. Options: {', '.join(sorted(devices))}"
                )
        if name not in devices:
            raise FortiOSError(
                f"Device '{name}' is not in the config. "
                f"Options: {', '.join(sorted(devices))}"
            )
        if name not in self._clients:
            self._clients[name] = FortiGateClient(devices[name])
        return self._clients[name]

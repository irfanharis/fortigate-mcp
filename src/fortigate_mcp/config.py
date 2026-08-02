"""Load the device registry and global settings from config.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class DeviceConfig:
    name: str
    host: str
    token: str
    port: int = 443
    verify_ssl: bool = False
    vdom: str | None = None


@dataclass
class Config:
    read_only: bool = True
    devices: dict[str, DeviceConfig] = field(default_factory=dict)
    path: Path | None = None


def find_config_path() -> Path | None:
    env = os.environ.get("FORTIGATE_MCP_CONFIG")
    candidates = []
    if env:
        candidates.append(Path(env))
    candidates.append(Path.cwd() / "config.yaml")
    candidates.append(Path.home() / ".fortigate-mcp" / "config.yaml")
    for p in candidates:
        if p.is_file():
            return p
    return None


def default_config_path() -> Path:
    """Location where bootstrap writes a new config when none exists yet."""
    return Path.home() / ".fortigate-mcp" / "config.yaml"


def load_config(path: Path | None = None) -> Config:
    path = path or find_config_path()
    if path is None:
        return Config()

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    devices: dict[str, DeviceConfig] = {}
    for name, d in (raw.get("devices") or {}).items():
        d = d or {}
        if not d.get("host") or not d.get("token"):
            continue  # incomplete entry: skip it rather than failing entirely
        devices[name] = DeviceConfig(
            name=name,
            host=str(d["host"]),
            token=str(d["token"]),
            port=int(d.get("port", 443)),
            verify_ssl=bool(d.get("verify_ssl", False)),
            vdom=d.get("vdom") or None,
        )
    return Config(
        read_only=bool(raw.get("read_only", True)),
        devices=devices,
        path=path,
    )

"""One-time bootstrap over SSH: create an access profile + api-user, generate
the API token, verify the REST API, then save the device to config.yaml.

SSH credentials are only used for the duration of this process and are never
persisted.
"""
from __future__ import annotations

import argparse
import getpass
import re
import sys
import time
from pathlib import Path

import httpx
import paramiko
import yaml

from . import quirks
from .config import default_config_path, find_config_path

PROMPT_RE = re.compile(r"[#$] $")
MORE_MARKER = "--More--"


# ----------------------------------------------------------------------
# SSH plumbing
# ----------------------------------------------------------------------
def open_shell(host: str, port: int, user: str, password: str):
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(
        host, port=port, username=user, password=password,
        look_for_keys=False, allow_agent=False, timeout=15,
    )
    shell = ssh.invoke_shell(width=200)
    _read_until_prompt(shell, timeout=10)  # discard banner + initial prompt
    return ssh, shell


def _read_until_prompt(shell, timeout: float = 15.0) -> str:
    """Read output until the CLI prompt appears; auto-handle --More-- paging."""
    buf = ""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if shell.recv_ready():
            buf += shell.recv(65535).decode("utf-8", errors="replace")
            deadline = time.time() + timeout
            if buf.rstrip("\r\n ").endswith(MORE_MARKER.rstrip()) or MORE_MARKER in buf[-20:]:
                shell.send(" ")
                buf = buf.replace(MORE_MARKER, "")
                continue
            if PROMPT_RE.search(buf):
                return buf
        else:
            time.sleep(0.1)
    return buf  # timed out — return what we have, caller decides


def run_cmd(shell, cmd: str, timeout: float = 15.0) -> str:
    shell.send(cmd + "\n")
    out = _read_until_prompt(shell, timeout=timeout)
    if "Command fail" in out or "command parse error" in out.lower():
        raise RuntimeError(f"Command failed on the FortiGate:\n  {cmd}\n{out}")
    return out


def run_block(shell, lines: list[str]) -> str:
    return "".join(run_cmd(shell, line) for line in lines)


# ----------------------------------------------------------------------
# Bootstrap steps
# ----------------------------------------------------------------------
def detect_device(shell) -> tuple[quirks.Version, bool]:
    """Get the FortiOS version and whether the device runs multi-VDOM mode."""
    out = run_cmd(shell, "get system status")
    version = quirks.parse_version(out)
    if version is None:
        raise RuntimeError(f"Could not parse the FortiOS version from:\n{out}")
    quirks.check_supported(version)
    multi_vdom = bool(
        re.search(r"Virtual domain configuration:\s*(multiple|enable|split-task)", out)
    )
    return version, multi_vdom


def accprofile_commands(profile_name: str, read_write: bool) -> list[str]:
    rw = "read-write" if read_write else "read"
    return [
        "config system accprofile",
        f'edit "{profile_name}"',
        "set sysgrp read",
        f"set fwgrp {rw}",
        f"set netgrp {rw}",
        f"set vpngrp {rw}",
        "set utmgrp read",
        "set loggrp read",
        "next",
        "end",
    ]


def api_user_commands(
    api_user: str, profile_name: str, vdom: str, trusthost: str | None
) -> list[str]:
    lines = [
        "config system api-user",
        f'edit "{api_user}"',
        f'set accprofile "{profile_name}"',
        f'set vdom "{vdom}"',
    ]
    if trusthost:
        ip, _, mask = trusthost.partition("/")
        mask = _prefix_to_netmask(mask) if mask else "255.255.255.255"
        lines += [
            "config trusthost",
            "edit 1",
            f"set ipv4-trusthost {ip} {mask}",
            "next",
            "end",
        ]
    lines += ["next", "end"]
    return lines


def _prefix_to_netmask(prefix: str) -> str:
    n = int(prefix)
    bits = (0xFFFFFFFF << (32 - n)) & 0xFFFFFFFF if n else 0
    return ".".join(str((bits >> s) & 0xFF) for s in (24, 16, 8, 0))


def generate_key(shell, api_user: str) -> str:
    out = run_cmd(shell, f"execute api-user generate-key {api_user}")
    m = re.search(r"New API key:\s*(\S+)", out)
    if not m:
        raise RuntimeError(f"No token found in the generate-key output:\n{out}")
    return m.group(1)


def verify_api(host: str, api_port: int, token: str) -> dict:
    resp = httpx.get(
        f"https://{host}:{api_port}/api/v2/monitor/system/status",
        headers={"Authorization": f"Bearer {token}"},
        verify=False, timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def save_device(
    name: str, host: str, api_port: int, token: str, vdom: str | None
) -> Path:
    path = find_config_path() or default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = {}
    if path.is_file():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw.setdefault("read_only", True)
    raw.setdefault("devices", {})
    raw["devices"][name] = {
        "host": host,
        "port": api_port,
        "token": token,
        "verify_ssl": False,
        "vdom": vdom,
    }
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path


# ----------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(
        prog="fortigate-mcp-bootstrap",
        description="Initial setup: create an API user on the FortiGate over "
        "SSH and save its token to the fortigate-mcp config.",
    )
    ap.add_argument("--host", required=True, help="FortiGate IP/hostname")
    ap.add_argument("--ssh-port", type=int, default=22)
    ap.add_argument("--ssh-user", default="admin")
    ap.add_argument("--api-port", type=int, default=443, help="HTTPS admin (GUI) port")
    ap.add_argument("--name", help="Device name in the config (default: --host)")
    ap.add_argument("--api-user", default="mcp-api", help="Name of the api-user to create")
    ap.add_argument("--profile", default="mcp_profile", help="Name of the access profile to create")
    ap.add_argument("--vdom", default="root", help="VDOM for the api-user")
    ap.add_argument(
        "--trusthost",
        help="IP of the machine running the MCP server (e.g. 192.168.1.50 or "
        "192.168.1.0/24). Strongly recommended; without it the API token can "
        "be used from any IP.",
    )
    ap.add_argument(
        "--read-write", action="store_true",
        help="Grant read-write permission (fwgrp/netgrp/vpngrp). Default: read-only.",
    )
    args = ap.parse_args()

    name = args.name or args.host
    password = getpass.getpass(f"SSH password for {args.ssh_user}@{args.host}: ")

    print(f"[1/6] Connecting over SSH to {args.host}:{args.ssh_port} ...")
    ssh, shell = open_shell(args.host, args.ssh_port, args.ssh_user, password)
    try:
        print("[2/6] Detecting version and VDOM mode ...")
        version, multi_vdom = detect_device(shell)
        ver_str = ".".join(map(str, version))
        print(f"      FortiOS v{ver_str}, multi-vdom={multi_vdom}")

        if multi_vdom:
            run_cmd(shell, "config global")

        print(f"[3/6] Creating access profile '{args.profile}' "
              f"({'read-write' if args.read_write else 'read-only'}) ...")
        run_block(shell, accprofile_commands(args.profile, args.read_write))

        print(f"[4/6] Creating api-user '{args.api_user}' (vdom={args.vdom}"
              + (f", trusthost={args.trusthost}" if args.trusthost else ", NO trusthost")
              + ") ...")
        if not args.trusthost:
            print("      WARNING: without --trusthost the token can be used from any IP.")
        run_block(shell, api_user_commands(args.api_user, args.profile, args.vdom, args.trusthost))

        print("[5/6] Generating API token ...")
        token = generate_key(shell, args.api_user)

        if multi_vdom:
            run_cmd(shell, "end")
    finally:
        ssh.close()
        del password

    print(f"[6/6] Verifying the REST API at https://{args.host}:{args.api_port} ...")
    try:
        data = verify_api(args.host, args.api_port, token)
        print(f"      OK — {data.get('results', {}).get('hostname', '?')} "
              f"responded via the API ({data.get('version', '?')}).")
    except Exception as e:
        print(f"      API verification FAILED: {e}")
        print("      The token was saved anyway. Check: HTTPS admin access on "
              "the interface, trusthost, and --api-port (sometimes 8443/4443).")

    path = save_device(name, args.host, args.api_port, token, args.vdom)
    print(f"\nDone. Device '{name}' saved to {path}")
    print(f"Token: {token[:4]}{'*' * max(len(token) - 4, 0)} (full token is in the config file)")
    print("\nRegister with your MCP client, e.g. for Claude Code:")
    print("  claude mcp add fortigate -- fortigate-mcp")


if __name__ == "__main__":
    sys.exit(main())

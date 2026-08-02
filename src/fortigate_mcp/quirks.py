"""FortiOS version differences are concentrated in this module.

Principle: one client for every version; only endpoints/fields that actually
changed between releases are mapped here. When a new difference is found in
the field, add an entry to ENDPOINTS — do not fork the client.
"""
from __future__ import annotations

Version = tuple[int, int, int]

MIN_SUPPORTED: Version = (6, 4, 0)

# key -> list of (min_version, path). The path with the highest min_version
# that is still <= the device version wins. Real entries get added as
# differences are discovered; this structure is what client.endpoint() uses.
ENDPOINTS: dict[str, list[tuple[Version, str]]] = {
    # "ha_status": [((6, 4, 0), "monitor/system/ha-statistics")],
}


class UnsupportedVersion(Exception):
    pass


def parse_version(text: str) -> Version | None:
    """Parse 'v7.2.8' / 'FortiGate-60F v7.2.8,build1639' -> (7, 2, 8)."""
    import re

    m = re.search(r"v(\d+)\.(\d+)\.(\d+)", text)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def check_supported(version: Version) -> None:
    if version < MIN_SUPPORTED:
        raise UnsupportedVersion(
            f"FortiOS {'.'.join(map(str, version))} is not supported "
            f"(minimum {'.'.join(map(str, MIN_SUPPORTED))}). "
            "Releases below 6.4 are end-of-life."
        )


def endpoint(key: str, version: Version, default: str) -> str:
    best = default
    best_min: Version = (0, 0, 0)
    for min_ver, path in ENDPOINTS.get(key, []):
        if min_ver <= version and min_ver >= best_min:
            best, best_min = path, min_ver
    return best

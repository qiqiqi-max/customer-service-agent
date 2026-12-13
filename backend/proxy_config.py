"""Normalize proxy exclusions before SDK HTTP clients are initialized."""

import os
from ipaddress import IPv6Address


def normalize_proxy_exclusions() -> None:
    """Keep proxy settings intact while making IPv6 NO_PROXY entries httpx-safe."""
    for name in ('NO_PROXY', 'no_proxy'):
        value = os.environ.get(name)
        if not value:
            continue

        entries = value.split(',')
        for index, entry in enumerate(entries):
            entry = entry.strip()
            if not (entry.startswith('[') and entry.endswith(']')):
                continue
            host = entry[1:-1]
            try:
                IPv6Address(host)
            except ValueError:
                continue
            # httpx brackets IPv6 addresses itself; pre-bracketed entries become
            # invalid wildcard URL patterns such as all://*[::1].
            entries[index] = host

        normalized = ','.join(entries)
        if normalized != value:
            os.environ[name] = normalized

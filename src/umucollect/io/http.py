from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter


class _IPv4Adapter(HTTPAdapter):
    """Bind outgoing connections to an IPv4 address, so only IPv4 is used."""

    def init_poolmanager(self, *args, **kwargs):
        kwargs["source_address"] = ("0.0.0.0", 0)
        return super().init_poolmanager(*args, **kwargs)


def ipv4_session() -> requests.Session:
    """A requests session that only connects over IPv4.

    On servers without working IPv6 (like the UMU one towards Google), Python tries IPv6 first
    and waits for a timeout on every request; curl and browsers fall back automatically.
    """
    session = requests.Session()
    adapter = _IPv4Adapter()
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session

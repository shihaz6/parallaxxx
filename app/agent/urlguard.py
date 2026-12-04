"""Stops page fetching from reaching private networks.

A URL is refused when it is not http(s), when its host does not resolve, or when any
address it resolves to is not a public one (loopback, private, link-local such as the
cloud metadata address 169.254.169.254, multicast, reserved and so on). The check runs
before each request and each redirect hop, so a public page cannot redirect the fetcher
to an internal address.

Limitation: the check and the actual connection each resolve the host, so a hostname
whose DNS answer changes between the two can still get through (DNS rebinding).
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

import httpx

Resolver = Callable[[str], Awaitable[list[str]]]


class UnsafeURLError(Exception):
    """Raised when a URL must not be fetched."""


async def resolve_host(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def _public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop an IPv6 zone such as %eth0
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global


async def check_public_url(url: str, resolve: Resolver | None = None) -> None:
    """Return normally if the URL may be fetched. Raise UnsafeURLError otherwise."""
    resolver = resolve or resolve_host
    parsed = urlparse(url)
    host = parsed.hostname
    if parsed.scheme not in ("http", "https") or not host:
        raise UnsafeURLError(f"not an http(s) URL with a host: {url}")

    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        try:
            addresses = await resolver(host)
        except OSError as exc:
            raise UnsafeURLError(f"{host} does not resolve") from exc
    if not addresses:
        raise UnsafeURLError(f"{host} does not resolve")

    for address in addresses:
        if not _public_address(address):
            raise UnsafeURLError(f"{host} points at a non-public address ({address})")


def public_only_hook(resolve: Resolver | None = None):
    """An httpx request hook. Attached to a client, it checks every request, redirects included."""

    async def check(request: httpx.Request) -> None:
        await check_public_url(str(request.url), resolve)

    return check

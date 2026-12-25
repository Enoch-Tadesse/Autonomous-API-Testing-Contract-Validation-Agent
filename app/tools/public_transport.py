"""An HTTP transport that only reaches public internet addresses.

A server that tests APIs for strangers must not become their way into its own network. Checking a URL before the
request isn't enough, because its host name can resolve to another address the second time, so this resolves the
name once, checks the result and connects to exactly that address.
"""
from __future__ import annotations
import asyncio
import ipaddress
import socket
import time
from typing import AsyncIterator, List

import httpx

MAX_RESPONSE_BYTES = 2_000_000
MAX_RESPONSE_SECONDS = 20
# Ranges that wrap an IPv4 address, which could be a private one
_WRAPPED = [ipaddress.ip_network(net) for net in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")]


class NotPublic(httpx.ConnectError):
    """The address isn't on the public internet."""


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not any(ip in net for net in _WRAPPED if net.version == ip.version)


async def resolve_host(host: str, port: int) -> List[str]:
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise httpx.ConnectError(f"The host {host} doesn't exist") from None
    return [entry[4][0] for entry in found]


class _LimitedStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream):
        self._stream = stream
        self._deadline = time.monotonic() + MAX_RESPONSE_SECONDS

    async def __aiter__(self) -> AsyncIterator[bytes]:
        size = 0
        async for chunk in self._stream:
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise httpx.ReadError("The response is too large")
            if time.monotonic() > self._deadline:
                raise httpx.ReadTimeout("The response took too long")
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class PublicTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        port = request.url.port or (443 if request.url.scheme == "https" else 80)
        addresses = await resolve_host(host, port)
        if not addresses or not all(is_public(address) for address in addresses):
            raise NotPublic(f"{host} is not a public address")
        address = next((a for a in addresses if ":" not in a), addresses[0])
        headers = httpx.Headers(request.headers)  # keeps the original Host header
        headers["Accept-Encoding"] = "identity"  # a small compressed response could unpack to gigabytes
        response = await self._inner.handle_async_request(httpx.Request(
            request.method,
            request.url.copy_with(host=address),
            headers=headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},  # the certificate must match the name
        ))
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            await response.aclose()
            raise httpx.ReadError("The API sent a compressed response, which this server doesn't accept")
        return httpx.Response(
            response.status_code, headers=response.headers, stream=_LimitedStream(response.stream),
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        await self._inner.aclose()

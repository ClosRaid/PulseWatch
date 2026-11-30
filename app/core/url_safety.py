"""SSRF protection for monitored URLs.

``parse_public_url`` performs the checks that need no network access and is used
for request validation. ``ensure_url_is_safe`` additionally resolves the host name
and verifies every resolved address. It must be called when a monitor is saved
and again immediately before every outgoing HTTP request, because DNS answers can
change between the two moments.
"""

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.exceptions import UnsafeUrlError, UrlResolutionError

MAX_URL_LENGTH = 2048
DNS_TIMEOUT_SECONDS = 5.0

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
_INTERNAL_DOMAIN_SUFFIXES = (
    "localhost",
    "local",
    "localdomain",
    "internal",
    "intranet",
    "lan",
    "home.arpa",
)
_NAT64_NETWORK = ipaddress.IPv6Network("64:ff9b::/96")

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


@dataclass(frozen=True)
class ParsedUrl:
    url: str
    scheme: str
    hostname: str
    port: int


@dataclass(frozen=True)
class ValidatedTarget:
    """A URL whose host resolved only to public addresses.

    An HTTP client should connect to one of ``addresses`` instead of resolving the
    host name a second time, which closes the DNS rebinding window.
    """

    url: str
    scheme: str
    hostname: str
    port: int
    addresses: tuple[str, ...]


def is_public_ip(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.teredo is not None:
            return False
        if ip.sixtofour is not None:
            return is_public_ip(ip.sixtofour)
        if ip in _NAT64_NETWORK:
            return is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return ip.is_global


def _parse_ip(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _ensure_public_hostname(hostname: str) -> None:
    for suffix in _INTERNAL_DOMAIN_SUFFIXES:
        if hostname == suffix or hostname.endswith(f".{suffix}"):
            raise UnsafeUrlError("Internal host names are not allowed")
    labels = hostname.split(".")
    if len(labels) < 2:
        raise UnsafeUrlError("Single-label host names are not allowed")
    top_label = labels[-1]
    if top_label.isdigit() or top_label.startswith("0x"):
        # Сокращённые формы IPv4, например «127.1» или «0x7f.1», операционная система
        # интерпретирует как IP-адреса, поэтому такие значения отклоняются.
        raise UnsafeUrlError("Numeric host names are not allowed")


def parse_public_url(url: str) -> ParsedUrl:
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeUrlError("URL is too long")
    if any(ch.isspace() or ch == "\\" or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise UnsafeUrlError("URL must not contain whitespace or control characters")

    try:
        parts = urlsplit(url)
        port = parts.port
        hostname = parts.hostname
    except ValueError:
        raise UnsafeUrlError("URL is malformed") from None

    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise UnsafeUrlError("URL scheme must be http or https")
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrlError("URL must not contain credentials")
    hostname = (hostname or "").rstrip(".").lower()
    if not hostname:
        raise UnsafeUrlError("URL must contain a host")
    if port == 0:
        raise UnsafeUrlError("URL port is invalid")

    ip = _parse_ip(hostname)
    if ip is not None:
        if not is_public_ip(ip):
            raise UnsafeUrlError("Non-public IP addresses are not allowed")
    else:
        _ensure_public_hostname(hostname)

    return ParsedUrl(
        url=url,
        scheme=scheme,
        hostname=hostname,
        port=port or _DEFAULT_PORTS[scheme],
    )


async def _resolve(hostname: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM),
            timeout=DNS_TIMEOUT_SECONDS,
        )
    except (socket.gaierror, TimeoutError, UnicodeError):
        raise UrlResolutionError("Host name could not be resolved") from None
    return [str(info[4][0]) for info in infos]


async def ensure_url_is_safe(url: str) -> ValidatedTarget:
    parsed = parse_public_url(url)

    literal_ip = _parse_ip(parsed.hostname)
    if literal_ip is not None:
        addresses = [str(literal_ip)]
    else:
        addresses = list(dict.fromkeys(await _resolve(parsed.hostname, parsed.port)))
        if not addresses:
            raise UrlResolutionError("Host name could not be resolved")

    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            raise UnsafeUrlError("Host resolved to an invalid address") from None
        if not is_public_ip(ip):
            raise UnsafeUrlError("Host resolves to a non-public address")

    return ValidatedTarget(
        url=parsed.url,
        scheme=parsed.scheme,
        hostname=parsed.hostname,
        port=parsed.port,
        addresses=tuple(addresses),
    )

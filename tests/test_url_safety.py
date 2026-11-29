import pytest

from app.core import url_safety
from app.core.exceptions import UnsafeUrlError, UrlResolutionError
from app.core.url_safety import ensure_url_is_safe, parse_public_url

BLOCKED_URLS = [
    "http://localhost/",
    "http://LOCALHOST./",
    "http://api.localhost/",
    "http://127.0.0.1/",
    "http://10.0.0.1/",
    "http://192.168.1.1/",
    "http://172.16.0.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://0.0.0.0/",
    "http://100.64.0.1/",
    "http://224.0.0.1/",
    "http://[::1]/",
    "http://[fe80::1]/",
    "http://[fc00::1]/",
    "http://[::ffff:127.0.0.1]/",
    "http://[::ffff:10.0.0.1]/",
    "http://[64:ff9b::7f00:1]/",
    "http://[2002:7f00:1::]/",
    "http://service/",
    "http://db.internal/",
    "http://printer.local/",
    "http://127.1/",
    "http://2130706433/",
    "http://0x7f.1/",
]

MALFORMED_URLS = [
    "",
    "example.com",
    "http://",
    "https:///path",
    "file:///etc/passwd",
    "ftp://example.com/",
    "javascript:alert(1)",
    "http://user:pass@example.com/",
    "http://example.com@127.0.0.1/",
    "http://exa mple.com/",
    "http://example.com\\@127.0.0.1/",
    "http://example.com:0/",
    "http://example.com:99999/",
    "http://[::1/",
    "http://example.com/" + "a" * 2100,
]


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_parse_blocks_internal_destinations(url):
    with pytest.raises(UnsafeUrlError):
        parse_public_url(url)


@pytest.mark.parametrize("url", MALFORMED_URLS)
def test_parse_rejects_malformed_or_non_http_urls(url):
    with pytest.raises(UnsafeUrlError):
        parse_public_url(url)


@pytest.mark.parametrize(
    ("url", "hostname", "port", "scheme"),
    [
        ("https://example.com/health", "example.com", 443, "https"),
        ("HTTP://Example.COM", "example.com", 80, "http"),
        ("https://api.example.org:8443/v1?x=1", "api.example.org", 8443, "https"),
        ("http://93.184.216.34/", "93.184.216.34", 80, "http"),
        ("http://[2606:4700:4700::1111]/", "2606:4700:4700::1111", 80, "http"),
    ],
)
def test_parse_accepts_public_urls(url, hostname, port, scheme):
    parsed = parse_public_url(url)

    assert parsed.hostname == hostname
    assert parsed.port == port
    assert parsed.scheme == scheme


def _resolver(*answers):
    pending = list(answers)

    async def resolve(hostname, port):
        answer = pending.pop(0) if len(pending) > 1 else pending[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    return resolve


async def test_ensure_returns_validated_addresses(monkeypatch):
    monkeypatch.setattr(
        url_safety,
        "_resolve",
        _resolver(["93.184.216.34", "93.184.216.34", "2606:4700:4700::1111"]),
    )

    target = await ensure_url_is_safe("https://example.com/health")

    assert target.addresses == ("93.184.216.34", "2606:4700:4700::1111")
    assert target.port == 443


async def test_ensure_blocks_host_resolving_to_private_address(monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", _resolver(["10.0.0.5"]))

    with pytest.raises(UnsafeUrlError):
        await ensure_url_is_safe("https://example.com/")


async def test_ensure_blocks_when_any_resolved_address_is_private(monkeypatch):
    monkeypatch.setattr(
        url_safety, "_resolve", _resolver(["93.184.216.34", "192.168.0.10"])
    )

    with pytest.raises(UnsafeUrlError):
        await ensure_url_is_safe("https://example.com/")


async def test_ensure_blocks_host_resolving_to_loopback_ipv6(monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", _resolver(["::1"]))

    with pytest.raises(UnsafeUrlError):
        await ensure_url_is_safe("https://example.com/")


async def test_ensure_raises_resolution_error_for_unresolvable_host(monkeypatch):
    monkeypatch.setattr(
        url_safety,
        "_resolve",
        _resolver(UrlResolutionError("Host name could not be resolved")),
    )

    with pytest.raises(UrlResolutionError):
        await ensure_url_is_safe("https://example.com/")


async def test_ensure_rechecks_dns_on_every_call(monkeypatch):
    monkeypatch.setattr(
        url_safety, "_resolve", _resolver(["93.184.216.34"], ["127.0.0.1"])
    )

    await ensure_url_is_safe("https://example.com/")
    with pytest.raises(UnsafeUrlError):
        await ensure_url_is_safe("https://example.com/")


async def test_ensure_does_not_use_dns_for_literal_ip(monkeypatch):
    async def fail(hostname, port):
        raise AssertionError("DNS must not be used for IP literals")

    monkeypatch.setattr(url_safety, "_resolve", fail)

    target = await ensure_url_is_safe("http://93.184.216.34/")
    assert target.addresses == ("93.184.216.34",)
    with pytest.raises(UnsafeUrlError):
        await ensure_url_is_safe("http://127.0.0.1/")

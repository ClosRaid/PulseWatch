"""Asynchronous HTTP availability checker.

The checker never touches the database: it performs one check and returns a
``CheckResult``. Error messages are fixed strings and never contain the monitored
URL, because URLs may carry secrets in the query string.
"""

import asyncio
import ssl
import time
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urljoin

import httpx

from app.core.exceptions import UnsafeUrlError, UrlResolutionError
from app.core.url_safety import ValidatedTarget, ensure_url_is_safe
from app.models.monitor_check import CheckStatus

# Читается только начало тела ответа; остальная часть отбрасывается при закрытии соединения.
MAX_RESPONSE_BYTES = 64 * 1024
MAX_REDIRECTS = 5

_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})


@dataclass(frozen=True)
class CheckResult:
    status: CheckStatus
    http_status_code: int | None
    response_time_ms: int | None
    error_message: str | None
    checked_at: datetime


class _RedirectNotAllowedError(Exception):
    """A redirect led to a destination that failed the safety check."""


class _TooManyRedirectsError(Exception):
    """The redirect limit was exceeded."""


class HttpChecker:
    """Runs GET checks through a shared ``httpx.AsyncClient``.

    The client is owned by the caller (see ``create_http_client``). Redirects are
    followed by the checker itself, never by the client.
    """

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def check(
        self,
        *,
        url: str,
        timeout_seconds: float,
        expected_status_code: int,
    ) -> CheckResult:
        """Check ``url``; ``timeout_seconds`` is a deadline for the whole check.

        The deadline covers DNS resolution, every redirect hop and reading the
        body, so a server that answers slowly byte by byte cannot exceed it.
        ``response_time_ms`` is only set when a response was received.
        """
        checked_at = datetime.now(UTC)
        started = time.perf_counter()
        try:
            async with asyncio.timeout(timeout_seconds):
                status_code = await self._fetch_status(
                    url, timeout_seconds, expected_status_code
                )
        except (
            UnsafeUrlError,
            _RedirectNotAllowedError,
            _TooManyRedirectsError,
            TimeoutError,
            httpx.HTTPError,
            httpx.InvalidURL,
        ) as exc:
            return CheckResult(
                status=CheckStatus.DOWN,
                http_status_code=None,
                response_time_ms=None,
                error_message=_failure_message(exc, timeout_seconds),
                checked_at=checked_at,
            )

        response_time_ms = round((time.perf_counter() - started) * 1000)
        if status_code == expected_status_code:
            return CheckResult(
                status=CheckStatus.UP,
                http_status_code=status_code,
                response_time_ms=response_time_ms,
                error_message=None,
                checked_at=checked_at,
            )
        return CheckResult(
            status=CheckStatus.DOWN,
            http_status_code=status_code,
            response_time_ms=response_time_ms,
            error_message=(
                f"Unexpected status code {status_code}, expected {expected_status_code}"
            ),
            checked_at=checked_at,
        )

    async def _fetch_status(
        self, url: str, timeout_seconds: float, expected_status_code: int
    ) -> int:
        # Если монитор ожидает код 3xx, ему нужно получить сам ответ с перенаправлением.
        follow_redirects = not 300 <= expected_status_code <= 399
        current_url = url

        for hop in range(MAX_REDIRECTS + 1):
            # Каждый адрес перенаправления повторно проверяется непосредственно перед запросом,
            # поэтому перенаправление не сможет привести к внутреннему адресу.
            try:
                target = await ensure_url_is_safe(current_url)
            except UrlResolutionError:
                raise
            except UnsafeUrlError:
                if hop == 0:
                    raise
                raise _RedirectNotAllowedError from None

            response = await self._send(target, current_url, timeout_seconds)
            next_url: str | None = None
            try:
                location = response.headers.get("location", "").strip()
                if (
                    follow_redirects
                    and response.status_code in _REDIRECT_STATUS_CODES
                    and location
                ):
                    next_url = urljoin(current_url, location)
                else:
                    await _discard_body(response)
                    return response.status_code
            finally:
                await response.aclose()
            current_url = next_url

        raise _TooManyRedirectsError

    async def _send(
        self, target: ValidatedTarget, current_url: str, timeout_seconds: float
    ) -> httpx.Response:
        """Send a GET to an address that was validated moments ago.

        The request goes to the IP address itself, so the host name is not
        resolved a second time (DNS rebinding). The original host stays in the
        ``Host`` header, and TLS uses it for SNI and certificate verification.
        """
        original = httpx.URL(current_url)
        addresses = target.addresses
        for index, address in enumerate(addresses):
            request = self._client.build_request(
                "GET",
                original.copy_with(host=_url_host(address)),
                headers={"Host": _host_header(original)},
                timeout=httpx.Timeout(timeout_seconds),
                extensions={"sni_hostname": original.host},
            )
            try:
                return await self._client.send(
                    request, stream=True, follow_redirects=False
                )
            except httpx.ConnectError:
                # Пробуем следующий проверенный адрес, например если IPv6 недоступен.
                if index == len(addresses) - 1:
                    raise
        raise RuntimeError("Validated target has no addresses")


async def _discard_body(response: httpx.Response) -> None:
    """Read at most ``MAX_RESPONSE_BYTES`` of the raw (still encoded) body."""
    received = 0
    async with aclosing(response.aiter_raw()) as chunks:
        async for chunk in chunks:
            received += len(chunk)
            if received >= MAX_RESPONSE_BYTES:
                break


def _url_host(address: str) -> str:
    return f"[{address}]" if ":" in address else address


def _host_header(url: httpx.URL) -> str:
    host = _url_host(url.host)
    return host if url.port is None else f"{host}:{url.port}"


def _has_cause(exc: BaseException, cause_type: type[BaseException]) -> bool:
    current: BaseException | None = exc
    while current is not None:
        if isinstance(current, cause_type):
            return True
        current = current.__cause__
    return False


def _failure_message(exc: Exception, timeout_seconds: float) -> str:
    if isinstance(exc, UrlResolutionError):
        return "DNS resolution failed"
    if isinstance(exc, UnsafeUrlError):
        return "URL points to a disallowed destination"
    if isinstance(exc, _RedirectNotAllowedError):
        return "Redirected to a disallowed destination"
    if isinstance(exc, _TooManyRedirectsError):
        return f"Too many redirects (limit {MAX_REDIRECTS})"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return f"Request timed out after {timeout_seconds:g}s"
    if isinstance(exc, httpx.InvalidURL):
        return "URL is invalid"
    if isinstance(exc, httpx.NetworkError):
        if _has_cause(exc, ssl.SSLError):
            return "TLS handshake failed"
        return "Connection failed"
    return f"Request failed ({type(exc).__name__})"

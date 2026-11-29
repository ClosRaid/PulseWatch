import httpx

USER_AGENT = "PulseWatch/0.1"
MAX_CONNECTIONS = 100


def create_http_client() -> httpx.AsyncClient:
    """Create the shared client used for all monitor checks.

    It is created once at application start-up and closed on shutdown, so the TLS
    context and the connection limits are shared between checks.

    * Redirects are never followed by the client: the checker follows them itself
      and validates every target first.
    * ``trust_env=False`` keeps proxy environment variables from sending requests
      through a proxy, which would bypass the SSRF checks.
    * Connections are not kept alive. The checker connects to an already validated
      IP address, so a pooled connection must never be reused for another host
      that happens to share the same address.
    """
    return httpx.AsyncClient(
        follow_redirects=False,
        trust_env=False,
        limits=httpx.Limits(
            max_connections=MAX_CONNECTIONS,
            max_keepalive_connections=0,
        ),
        headers={"User-Agent": USER_AGENT, "Connection": "close"},
    )

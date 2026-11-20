import ipaddress

from fastapi import Request

from app.config import get_settings


def _valid_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def client_ip(request: Request) -> str | None:
    """Client IP, honouring X-Forwarded-For only for the configured number of trusted proxies."""
    hops = get_settings().trusted_proxy_hops
    forwarded = request.headers.get("x-forwarded-for")
    if hops > 0 and forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return _valid_ip(parts[-min(hops, len(parts))])
    return _valid_ip(request.client.host if request.client else None)

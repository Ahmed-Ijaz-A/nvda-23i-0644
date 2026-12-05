"""Purpose: SSRF guard for subscriber URLs (https only, every resolved address must be public) and HMAC signing."""
import hashlib
import hmac
import ipaddress
import socket
from urllib.parse import urlsplit

METADATA = {ipaddress.ip_address("169.254.169.254"), ipaddress.ip_address("fd00:ec2::254")}
MAX_URL_LEN = 2048


def _resolve(host: str, port: int) -> list[str]:
    return list({ai[4][0] for ai in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})


def blocked_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return (a in METADATA or a.is_loopback or a.is_private or a.is_link_local or a.is_multicast
            or a.is_reserved or a.is_unspecified or not a.is_global)


def check_url(url: str, resolve=_resolve) -> tuple[bool, str]:
    """Returns (ok, reason). Reasons never contain the URL itself."""
    if not isinstance(url, str) or len(url) > MAX_URL_LEN:
        return False, "invalid_url"
    try:
        u = urlsplit(url.strip())
        port = u.port or 443
    except ValueError:
        return False, "invalid_url"
    if u.scheme != "https":
        return False, "https_required"
    if not u.hostname or u.username or u.password:
        return False, "invalid_host"
    try:
        ips = resolve(u.hostname, port)
    except (OSError, UnicodeError):
        return False, "dns_failed"
    if not ips:
        return False, "dns_failed"
    if any(blocked_ip(ip) for ip in ips):  # all addresses must be public (defeats mixed A records)
        return False, "blocked_address"
    return True, "ok"


def host_of(url: str) -> str:
    """Safe to log: hostname only (no path, query or credentials)."""
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

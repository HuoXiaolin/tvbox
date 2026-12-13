"""Fetch bounded samples from public HTTP(S) stream addresses and HLS children."""
from dataclasses import dataclass
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import quote, urljoin, urlsplit

TLS = ssl.create_default_context()
CHUNK = 384 * 1024


class Rejected(Exception):
    """A fixed reason code, never a source URL."""


@dataclass
class Sample:
    url: str
    body: bytes
    first_byte: float   # absolute monotonic timestamp
    seconds: float      # request to end of the sample, including redirects
    size: int           # whole resource size, or zero if not known
    midpoint: float = 0

    @property
    def bps(self):
        return 8 * len(self.body) / max(0.001, self.seconds)


def remaining(deadline, maximum=4):
    sec = deadline - time.monotonic()
    if sec <= 0:
        raise TimeoutError
    return min(maximum, sec)


def public_address(address):
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return str(ip) != "168.63.129.16" and ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback
                                 or ip.is_link_local or ip.is_unspecified)


def connect(url, deadline, maximum=4):
    if len(url) > 4096 or "\\" in url or any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise Rejected("unsafeUrl")
    p = urlsplit(url)
    if (p.scheme not in ("http", "https") or not p.hostname or p.username is not None
            or "%" in p.hostname or p.port == 0):
        raise Rejected("unsafeUrl")
    tls = p.scheme == "https"
    port = p.port or (443 if tls else 80)
    host = p.hostname.encode("idna").decode("ascii")
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses or not all(public_address(a[4][0]) for a in addresses):
        raise Rejected("nonPublic")
    # Connect only to a checked address. Keep the original Host and TLS server name.
    for family, kind, protocol, _, address in sorted(addresses, key=lambda a: a[0] != socket.AF_INET):
        sock = socket.socket(family, kind, protocol)
        try:
            sock.settimeout(remaining(deadline, maximum))
            sock.connect(address)
            if tls:
                sock = TLS.wrap_socket(sock, server_hostname=host)
            cls = http.client.HTTPSConnection if tls else http.client.HTTPConnection
            conn = cls(host, port, timeout=remaining(deadline, maximum))
            conn.sock = sock
            return conn, sock, p
        except OSError as exc:
            sock.close()
            last = exc
    raise last


def playback_headers(headers):
    public = {}
    if not isinstance(headers, dict):
        return public
    for k, v in (headers or {}).items():
        if (k.lower() in ("user-agent", "referer") and isinstance(v, str)
                and len(v) <= 512 and v.isascii() and v.isprintable()):
            public[k.title()] = v
    return public


def fetch(url, deadline, limit=CHUNK, byte_range=None, *, catalog=False, headers=None):
    """Follow a bounded number of redirects. Validate every hop including media URLs."""
    start = time.monotonic()
    maximum = 10 if catalog else 4
    headers = {"User-Agent": "TVBoxSubscription/2.0", "Accept-Encoding": "identity",
               **playback_headers(headers)}
    if byte_range:
        offset, length = byte_range
        limit = min(length, limit)
        headers["Range"] = f"bytes={offset}-{offset+limit-1}"
    for _ in range(5):
        conn, sock, p = connect(url, deadline, maximum)
        try:
            target = quote(p.path or "/", safe="/:@!$&'()*+,;=%-._~")
            if p.query:
                target += "?" + quote(p.query, safe="/?:@!$&'()*+,;=%-._~")
            conn.request("GET", target, headers=headers)
            with conn.getresponse() as r:
                if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                    url = urljoin(url, r.getheader("Location"))
                    continue
                if r.status not in (200, 206):
                    raise Rejected(f"http{r.status // 100}xx")
                if byte_range and (r.status != 206 or not r.getheader("Content-Range", "").startswith(
                        f"bytes {byte_range[0]}-")):
                    raise Rejected("byteRange")
                if not catalog and r.getheader("Content-Type", "").lower().startswith(("text/html", "application/json")):
                    raise Rejected("notMedia")
                size = byte_range[1] if byte_range else (r.length or 0)
                data = bytearray()
                first = mid = 0
                while len(data) < limit:
                    if r.isclosed():
                        break
                    if sock.fileno() >= 0:
                        sock.settimeout(remaining(deadline, maximum))
                    chunk = r.read1(min(32768, limit - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    now = time.monotonic()
                    first = first or now
                    if not mid and len(data) >= limit // 2:
                        mid = now - start
                    if now > deadline:
                        raise TimeoutError
                if not data or len(data) < min(size, limit):
                    raise Rejected("shortRead")
                if not size and len(data) < limit:
                    size = len(data)
                return Sample(url, bytes(data), first, time.monotonic()-start, size, mid)
        finally:
            conn.close()
    raise Rejected("redirects")

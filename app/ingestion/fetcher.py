"""Download a public web page without letting a URL reach private systems (SSRF).

The standard library is used on purpose: the connection is made to the exact IP
address that was checked, so a second DNS answer cannot redirect it (rebinding).
Environment proxy settings are not used.
"""

import http.client
import ipaddress
import socket
import ssl
import threading
import time
import zlib
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit

import certifi

MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = 20.0
PORTS = {"http": 80, "https": 443}
CONTENT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}
REDIRECTS = {301, 302, 303, 307, 308}
IPV6_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")
USER_AGENT = "ai-market-intelligence/0.3"


class FetchError(ValueError):
    """The page could not be fetched. The message is safe to show to a user."""


@dataclass(frozen=True)
class Response:
    url: str  # final URL after redirects
    body: bytes
    content_type: str
    charset: str | None


@dataclass(frozen=True)
class _Target:
    scheme: str
    host: str
    port: int
    path: str


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if ip.version == 6:
        # Excludes mapped, NAT64 and tunnel forms that can hide an IPv4 target.
        if ip not in IPV6_GLOBAL_UNICAST or ip.sixtofour or ip.teredo:
            return False
    return ip.is_global and not ip.is_multicast


def _parse(url: str) -> _Target:
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port
        if scheme not in PORTS or not host:
            raise FetchError("only http and https URLs can be fetched")
        if parts.username or parts.password:
            raise FetchError("URLs containing credentials are not allowed")
        if port not in (None, PORTS[scheme]):
            raise FetchError("only the default web ports are allowed")
        if ":" not in host:
            host = host.encode("idna").decode("ascii")
    except FetchError:
        raise
    except ValueError as error:  # includes UnicodeError from IDNA
        raise FetchError("the URL is not valid") from error
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parts.query:
        path += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=-._~?")
    return _Target(scheme, host, PORTS[scheme], path)


def _resolve(target: _Target) -> list[str]:
    try:
        infos = socket.getaddrinfo(target.host, target.port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise FetchError("the host name could not be resolved") from error
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    # One private answer is enough to reject the host. The address is not echoed.
    if not addresses or not all(is_public_address(address) for address in addresses):
        raise FetchError("the URL points to an address that is not allowed")
    return addresses


def _ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    return context


class _PinnedConnection(http.client.HTTPConnection):
    """Connect to a checked IP while keeping the host name for Host and TLS."""

    def __init__(self, target: _Target, address: str, timeout: float) -> None:
        super().__init__(target.host, target.port, timeout=timeout)
        self.default_port = target.port  # keeps ":443" out of the Host header
        self._address = address
        self._tls = target.scheme == "https"

    def connect(self) -> None:
        sock = socket.create_connection((self._address, self.port), self.timeout)
        if self._tls:
            try:
                sock = _ssl_context().wrap_socket(sock, server_hostname=self.host)
            except BaseException:
                sock.close()
                raise
        self.sock = sock


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise FetchError("the request timed out")
    return left


def _connect(target: _Target, deadline: float) -> _PinnedConnection:
    failure: Exception | None = None
    for address in _resolve(target):
        connection = _PinnedConnection(target, address, _remaining(deadline))
        try:
            connection.connect()
            return connection
        except ssl.SSLCertVerificationError as error:
            raise FetchError("the site's TLS certificate could not be verified") from error
        except OSError as error:
            failure = error
    raise FetchError("could not connect to the site") from failure


def _abort(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # already closed


def _read_body(response: http.client.HTTPResponse, deadline: float) -> bytes:
    body = bytearray()
    while chunk := response.read1(65536):
        body += chunk
        _remaining(deadline)
        if len(body) > MAX_BYTES:
            raise FetchError("the page is too large")
    _remaining(deadline)
    if response.length:  # fewer bytes than Content-Length promised
        raise FetchError("the response was incomplete")

    encoding = (response.getheader("Content-Encoding") or "identity").lower()
    if encoding == "identity":
        return bytes(body)
    if encoding != "gzip":
        raise FetchError("unsupported content encoding")
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = decompressor.decompress(bytes(body), MAX_BYTES + 1)
    except zlib.error as error:
        raise FetchError("the compressed response is invalid") from error
    if len(data) > MAX_BYTES:
        raise FetchError("the page is too large")
    if not decompressor.eof:
        raise FetchError("the response was incomplete")
    return data


def _request(url: str, deadline: float) -> Response | str:
    """Make one request. Return the page, or the next URL for a redirect."""
    target = _parse(url)
    connection = _connect(target, deadline)
    sock = connection.sock
    # Per-read timeouts do not stop a slow trickle, so enforce a total limit too.
    watchdog = threading.Timer(max(deadline - time.monotonic(), 0), _abort, (sock,))
    watchdog.start()
    try:
        connection.request(
            "GET",
            target.path,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,text/plain",
                "Accept-Encoding": "identity",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        try:
            if response.status in REDIRECTS:
                location = response.getheader("Location")
                if not location:
                    raise FetchError("redirect without a destination")
                return urljoin(url, location)
            if response.status != 200:
                raise FetchError(f"the site returned HTTP {response.status}")
            content_type = response.headers.get_content_type()
            if content_type not in CONTENT_TYPES:
                raise FetchError(f"unsupported content type: {content_type}")
            body = _read_body(response, deadline)
            return Response(url, body, content_type, response.headers.get_content_charset())
        finally:
            response.close()
    except (OSError, http.client.HTTPException) as error:
        _remaining(deadline)
        raise FetchError("the request failed") from error
    except FetchError:
        raise
    except ValueError as error:
        raise FetchError("the request failed") from error
    finally:
        watchdog.cancel()
        connection.close()


def fetch(url: str, timeout: float = TIMEOUT_SECONDS) -> Response:
    """GET a public page. Every redirect is parsed, resolved and checked again."""
    deadline = time.monotonic() + timeout
    for _ in range(MAX_REDIRECTS + 1):
        outcome = _request(url, deadline)
        if isinstance(outcome, Response):
            return outcome
        url = outcome
    raise FetchError("too many redirects")

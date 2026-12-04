"""SSRF and fetch limits. A local server stands in for the public internet."""

import gzip
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.ingestion import fetcher
from app.ingestion.fetcher import FetchError, fetch, is_public_address

PUBLIC_IP = "93.184.216.34"
HTML = b"<html><body><p>hello</p></body></html>"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],  # fmt: skip
)
def test_non_public_addresses_are_rejected(address):
    assert not is_public_address(address)


@pytest.mark.parametrize("address", [PUBLIC_IP, "2606:4700:4700::1111"])
def test_public_addresses_are_allowed(address):
    assert is_public_address(address)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/a",
        "http://127.0.0.1/",
        "http://localhost/",
        "http://[::1]/",
        "http://2130706433/",
        "http://169.254.169.254/latest/meta-data",
        "http://user:pass@example.com/",
        "http://example.com:8080/",
        "http://",
    ],  # fmt: skip
)
def test_dangerous_urls_are_refused_before_connecting(url, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("must not connect")

    monkeypatch.setattr(socket, "create_connection", fail)
    with pytest.raises(FetchError):
        fetch(url)


def _fake_dns(monkeypatch, table):
    real = socket.getaddrinfo

    def getaddrinfo(host, port, *args, **kwargs):
        if host not in table:
            return real(host, port, *args, **kwargs)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in table[host]]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


def test_one_private_dns_answer_rejects_the_host(monkeypatch):
    _fake_dns(monkeypatch, {"mixed.test": [PUBLIC_IP, "10.0.0.1"]})
    with pytest.raises(FetchError, match="not allowed"):
        fetch("http://mixed.test/")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        html = ("Content-Type", "text/html; charset=utf-8")
        if self.path == "/ok":
            self._send(200, HTML, [html])
        elif self.path == "/host":
            self._send(200, self.headers["Host"].encode(), [html])
        elif self.path == "/redirect-ok":
            self._send(302, headers=[("Location", "/ok")])
        elif self.path == "/redirect-private":
            self._send(302, headers=[("Location", "http://internal.test/secret")])
        elif self.path == "/loop":
            self._send(302, headers=[("Location", "/loop")])
        elif self.path == "/large":
            self._send(200, b"x" * 5000, [html])
        elif self.path == "/gzip":
            self._send(200, gzip.compress(HTML), [html, ("Content-Encoding", "gzip")])
        elif self.path == "/bomb":
            self._send(200, gzip.compress(b"x" * 5000), [html, ("Content-Encoding", "gzip")])
        elif self.path == "/short":
            self._send(200, b"abc", [html, ("Content-Length", "100")])
        elif self.path == "/pdf":
            self._send(200, b"%PDF", [("Content-Type", "application/pdf")])
        elif self.path == "/slow":
            self.send_response(200)
            self.send_header(*html)
            self.end_headers()
            try:
                for _ in range(50):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass
        else:
            self._send(404)


@pytest.fixture
def server(monkeypatch):
    """Serve 'public.test' locally and record every address the fetcher dials."""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    dialled = []
    real_connect = socket.create_connection

    def connect(address, *args, **kwargs):
        dialled.append(address[0])
        return real_connect(("127.0.0.1", httpd.server_port), *args, **kwargs)

    _fake_dns(monkeypatch, {"public.test": [PUBLIC_IP], "internal.test": ["10.0.0.1"]})
    monkeypatch.setattr(socket, "create_connection", connect)
    yield dialled
    httpd.shutdown()
    httpd.server_close()


def test_connects_to_the_checked_ip_and_keeps_the_host_name(server):
    assert fetch("http://public.test/host").body == b"public.test"
    assert server == [PUBLIC_IP]


@pytest.mark.parametrize("path", ["/ok", "/redirect-ok", "/gzip"])
def test_successful_responses(server, path):
    assert fetch(f"http://public.test{path}").body == HTML


def test_redirect_to_a_private_address_is_blocked(server):
    with pytest.raises(FetchError, match="not allowed"):
        fetch("http://public.test/redirect-private")
    assert server == [PUBLIC_IP]  # the internal host was never dialled


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("/loop", "too many redirects"),
        ("/large", "too large"),
        ("/bomb", "too large"),
        ("/short", "incomplete"),
        ("/pdf", "content type"),
        ("/missing", "HTTP 404"),
    ],  # fmt: skip
)
def test_limits_and_errors(server, monkeypatch, path, message):
    monkeypatch.setattr(fetcher, "MAX_BYTES", 1000)
    with pytest.raises(FetchError, match=message):
        fetch(f"http://public.test{path}")


def test_slow_trickle_hits_the_total_timeout(server):
    started = time.monotonic()
    with pytest.raises(FetchError, match="timed out"):
        fetch("http://public.test/slow", timeout=0.5)
    assert time.monotonic() - started < 3

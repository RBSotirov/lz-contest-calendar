"""Read-only server: method/path hardening, content types and the headers on every response."""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path
from typing import Iterator

import pytest

from lzcc.render import inline_hashes
from lzcc.server import make_server

SECRET = "TOP-SECRET-OUTSIDE-CONTENT"


def _csp() -> str:
    script, style = inline_hashes()
    return (
        f"default-src 'none'; script-src 'sha256-{script}'; style-src 'sha256-{style}'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def request(self, method: str, path: str) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def get(self, path: str) -> tuple[int, dict[str, str], bytes]:
        return self.request("GET", path)


@pytest.fixture
def out(tmp_path: Path) -> Path:
    d = tmp_path / "out"
    d.mkdir()
    return d


@pytest.fixture
def client(out: Path) -> Iterator[Client]:
    server = make_server(out, 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield Client(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize(
    "path", ["/../", "/%2e%2e/", "/..%2fetc/passwd", "//etc/passwd", "/a/..%5c..%5cx", "/x%00.html", "/.hidden.html"]
)
def test_traversal_rejected(client: Client, out: Path, path: str) -> None:
    (out.parent / "secret.html").write_text(SECRET)
    status, _, body = client.get(path)
    assert status in (403, 404)
    assert SECRET.encode() not in body
    assert b"root:" not in body


def test_symlink_escape_rejected(client: Client, out: Path) -> None:
    outside = out.parent / "outside"
    outside.mkdir()
    (outside / "index.html").write_text(SECRET)
    (outside / "leak.html").write_text(SECRET)
    (out / "linkdir").symlink_to(outside, target_is_directory=True)
    (out / "link.html").symlink_to(outside / "leak.html")
    for path in ("/link.html", "/linkdir/leak.html", "/linkdir/", "/linkdir"):
        status, _, body = client.get(path)
        assert status in (301, 403, 404), path
        assert SECRET.encode() not in body


def test_symlink_inside_is_served(client: Client, out: Path) -> None:
    (out / "real.html").write_text("<p>ok</p>")
    (out / "alias.html").symlink_to(out / "real.html")
    assert client.get("/alias.html")[0] == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "CONNECT"])
def test_unsafe_methods_405(client: Client, method: str) -> None:
    status, headers, _ = client.request(method, "/index.html")
    assert status == 405
    assert headers["allow"] == "GET, HEAD"


def test_unknown_method_501(client: Client) -> None:
    assert client.request("BREW", "/")[0] == 501


def test_directory_without_slash_redirects(client: Client, out: Path) -> None:
    (out / "sub").mkdir()
    (out / "sub" / "index.html").write_text("<p>sub</p>")
    status, headers, _ = client.get("/sub")
    assert status == 301
    assert headers["location"] == "/sub/"


def test_redirect_cannot_be_open(client: Client, out: Path) -> None:
    (out / "sub").mkdir()
    status, headers, _ = client.get("//sub")
    assert status in (301, 403, 404)
    if status == 301:
        assert headers["location"] == "/sub/"


def test_directory_index_and_no_listing(client: Client, out: Path) -> None:
    (out / "sub").mkdir()
    (out / "sub" / "index.html").write_text("<p>sub</p>")
    (out / "bare").mkdir()
    (out / "bare" / "visible-name.html").write_text("x")
    status, _, body = client.get("/sub/")
    assert (status, body) == (200, b"<p>sub</p>")
    status, _, body = client.get("/bare/")
    assert status == 404
    assert b"visible-name" not in body
    assert b"Directory listing" not in body


def test_root_serves_index(client: Client, out: Path) -> None:
    (out / "index.html").write_text("<p>home</p>")
    assert client.get("/")[2] == b"<p>home</p>"
    assert client.get("/?q=1")[2] == b"<p>home</p>"


def test_security_headers_on_every_response(client: Client, out: Path) -> None:
    (out / "index.html").write_text("<p>home</p>")
    (out / "sub").mkdir()
    responses = [
        client.get("/"),  # 200
        client.get("/missing.html"),  # 404
        client.request("POST", "/"),  # 405
        client.get("/sub"),  # 301
        client.request("BREW", "/"),  # 501
        client.get("/healthz"),  # 503
    ]
    assert [r[0] for r in responses] == [200, 404, 405, 301, 501, 503]
    for _, headers, _ in responses:
        assert headers["content-security-policy"] == _csp()
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "no-referrer"


def test_content_types_and_cache(client: Client, out: Path) -> None:
    (out / "a.html").write_text("<p>a</p>")
    (out / "tok").mkdir()
    (out / "tok" / "contests.ics").write_text("BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    (out / "data.json").write_text("{}")
    (out / "notes.txt").write_text("nope")
    (out / "noext").write_text("nope")

    _, h, _ = client.get("/a.html")
    assert h["content-type"] == "text/html; charset=utf-8"
    assert h["cache-control"] == "max-age=300"
    status, h, body = client.get("/tok/contests.ics")
    assert status == 200 and body.startswith(b"BEGIN:VCALENDAR")
    assert h["content-type"] == "text/calendar; charset=utf-8"
    assert h["cache-control"] == "no-cache"
    _, h, _ = client.get("/data.json")
    assert h["content-type"] == "application/json"
    assert client.get("/notes.txt")[0] == 404
    assert client.get("/noext")[0] == 404


def test_head_has_headers_and_no_body(client: Client, out: Path) -> None:
    (out / "a.html").write_text("<p>a</p>")
    status, headers, body = client.request("HEAD", "/a.html")
    assert status == 200
    assert body == b""
    assert headers["content-length"] == str(len("<p>a</p>"))
    assert headers["content-type"] == "text/html; charset=utf-8"
    assert headers["x-content-type-options"] == "nosniff"
    assert client.request("HEAD", "/missing.html")[2] == b""


def test_healthz(client: Client, out: Path) -> None:
    status, headers, body = client.get("/healthz")
    assert status == 503
    assert headers["content-type"] == "application/json"
    assert json.loads(body)
    assert str(out).encode() not in body

    (out / "status.json").write_text('{"ok": true}')
    status, headers, body = client.get("/healthz")
    assert status == 200
    assert json.loads(body) == {"ok": True}
    assert headers["cache-control"] == "no-store"
    assert headers["content-type"] == "application/json"
    assert client.request("HEAD", "/healthz")[2] == b""


def test_overlong_path_is_a_404_not_a_dropped_connection(client: Client) -> None:
    status, headers, _ = client.get("/" + "a" * 300)
    assert status == 404
    assert "content-security-policy" in headers

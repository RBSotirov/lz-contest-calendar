"""Read-only server: method/path hardening, content types and the headers on every response."""

from __future__ import annotations

import http.client
import json
import struct
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from lzcc.render import TEMPLATES_DIR, inline_hashes, render_starting_pages
from lzcc.server import is_stale, make_server

SECRET = "TOP-SECRET-OUTSIDE-CONTENT"


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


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


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def stale_client(out: Path) -> Iterator[Callable[[FakeClock, datetime, timedelta], Client]]:
    servers: list[tuple[ThreadingHTTPServer, threading.Thread]] = []

    def start(clock: FakeClock, started_at: datetime, stale_after: timedelta) -> Client:
        server = make_server(out, 0, stale_after=stale_after, started_at=started_at, clock=clock)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        servers.append((server, thread))
        return Client(server.server_address[1])

    try:
        yield start
    finally:
        for server, thread in servers:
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


def test_security_headers_on_every_response(
    client: Client, out: Path, stale_client: Callable[[FakeClock, datetime, timedelta], Client]
) -> None:
    (out / "index.html").write_text("<p>home</p>")
    (out / "sub").mkdir()
    clock = FakeClock(T0)
    stale = stale_client(clock, T0 - timedelta(days=3), MAX_AGE)
    (out / "status.json").write_text(json.dumps({"last_success": _iso(T0 - timedelta(hours=13)), "stale": False}))
    stale_response = stale.get("/healthz")
    (out / "status.json").unlink()
    responses = [
        client.get("/"),  # 200
        client.get("/missing.html"),  # 404
        client.request("POST", "/"),  # 405
        client.get("/sub"),  # 301
        client.request("BREW", "/"),  # 501
        client.get("/healthz"),  # 503
        stale_response,  # 503, stale calendar
    ]
    assert [r[0] for r in responses] == [200, 404, 405, 301, 501, 503, 503]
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


@pytest.mark.parametrize(
    ("path", "content_type", "start"),
    [
        ("/favicon.svg", "image/svg+xml", b"<svg "),
        ("/favicon.ico", "image/x-icon", b"\x00\x00\x01\x00"),
        ("/robots.txt", "text/plain; charset=utf-8", b"User-agent: *\nAllow: /"),
    ],
)
def test_site_files_are_served_from_the_code_not_the_output_dir(
    client: Client, out: Path, path: str, content_type: str, start: bytes
) -> None:
    assert list(out.iterdir()) == []
    status, headers, body = client.get(path)
    assert status == 200 and body.startswith(start)
    assert headers["content-type"] == content_type
    assert headers["cache-control"] == "max-age=86400"
    assert headers["content-security-policy"] == _csp()
    assert client.request("HEAD", path)[2] == b""
    assert client.request("POST", path)[0] == 405


def test_favicon_ico_is_a_32px_png_icon() -> None:
    ico = (TEMPLATES_DIR / "favicon.ico").read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", ico)
    assert (reserved, kind, count) == (0, 1, 1)
    assert ico[6:8] == bytes([32, 32])
    size, offset = struct.unpack_from("<II", ico, 14)
    assert offset == 22 and offset + size == len(ico)
    assert ico[offset : offset + 8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack_from(">II", ico, offset + 16) == (32, 32)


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
    assert headers["cache-control"] == "no-store"
    assert json.loads(body) == {"status": "unavailable"}
    assert str(out).encode() not in body
    assert client.request("HEAD", "/healthz")[0] == 503

    (out / "status.json").write_text("")
    status, headers, body = client.get("/healthz")
    assert status == 503
    assert headers["cache-control"] == "no-store"
    assert json.loads(body) == {"status": "unavailable"}

    (out / "status.json").write_text('{"ok": true}')
    status, headers, body = client.get("/healthz")
    assert status == 200
    assert json.loads(body) == {"ok": True, "stale": False}
    assert headers["cache-control"] == "no-store"
    assert headers["content-type"] == "application/json"
    assert client.request("HEAD", "/healthz")[2] == b""


@pytest.mark.parametrize("content", ["not json", "[1]", '"text"', "null"])
def test_healthz_invalid_json_is_unavailable(client: Client, out: Path, content: str) -> None:
    (out / "status.json").write_text(content)
    status, headers, body = client.get("/healthz")
    assert status == 503
    assert json.loads(body) == {"status": "unavailable"}
    assert headers["cache-control"] == "no-store"


def test_healthz_fresh_success_is_200(
    out: Path, stale_client: Callable[[FakeClock, datetime, timedelta], Client]
) -> None:
    status_data = {"last_success": _iso(T0 - timedelta(hours=1)), "stale": False, "errors": ["Ж"], "count": 3}
    (out / "status.json").write_text(json.dumps(status_data))
    client = stale_client(FakeClock(T0), T0 - timedelta(days=1), MAX_AGE)
    status, _, body = client.get("/healthz")
    assert status == 200
    assert json.loads(body) == status_data


def test_healthz_stale_success_is_503(
    out: Path, stale_client: Callable[[FakeClock, datetime, timedelta], Client]
) -> None:
    status_data = {"last_success": _iso(T0 - MAX_AGE - timedelta(seconds=1)), "stale": False, "count": 3}
    (out / "status.json").write_text(json.dumps(status_data))
    client = stale_client(FakeClock(T0), T0 - timedelta(days=3), MAX_AGE)
    status, headers, body = client.get("/healthz")
    assert status == 503
    assert headers["content-type"] == "application/json"
    assert headers["cache-control"] == "no-store"
    assert json.loads(body) == {**status_data, "stale": True}
    assert json.loads((out / "status.json").read_text())["stale"] is False  # /healthz never rewrites the file


def test_healthz_never_succeeded_grace_then_503(
    out: Path, stale_client: Callable[[FakeClock, datetime, timedelta], Client]
) -> None:
    (out / "status.json").write_text(json.dumps({"last_success": None, "stale": False}))
    clock = FakeClock(T0)
    client = stale_client(clock, T0 - timedelta(hours=11), MAX_AGE)
    status, _, body = client.get("/healthz")
    assert (status, json.loads(body)["stale"]) == (200, False)
    clock.now = T0 - timedelta(hours=11) + MAX_AGE + timedelta(seconds=1)
    status, _, body = client.get("/healthz")
    assert (status, json.loads(body)["stale"]) == (503, True)


def test_overlong_path_is_a_404_not_a_dropped_connection(client: Client) -> None:
    status, headers, _ = client.get("/" + "a" * 300)
    assert status == 404
    assert "content-security-policy" in headers


T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
MAX_AGE = timedelta(hours=12)


@pytest.mark.parametrize(
    ("last_success", "now", "expected"),
    [
        (None, T0 + timedelta(hours=11), False),
        (None, T0 + timedelta(hours=12), False),  # exactly at the boundary is fresh
        (None, T0 + timedelta(hours=12, seconds=1), True),
        (_iso(T0 - timedelta(days=1)), T0 + timedelta(minutes=1), True),  # older than the start
        (_iso(T0 + timedelta(hours=1) - timedelta(hours=11)), T0 + timedelta(hours=1), False),
        (_iso(T0 + timedelta(hours=1) - timedelta(hours=13)), T0 + timedelta(hours=1), True),
        ("garbage", T0 + timedelta(hours=11), False),  # falls back to started_at
        ("garbage", T0 + timedelta(hours=13), True),
        (123, T0 + timedelta(hours=13), True),
        ("2026-11-30T12:00:00Z", T0 + timedelta(hours=12, seconds=1), True),
        ("2026-11-30T12:00:00+00:00", T0 + timedelta(hours=12, seconds=1), True),
        ("2026-11-30T12:00:00Z", T0 + timedelta(hours=12), False),
        ("2026-11-30T12:00:00", T0 + timedelta(hours=12), False),  # naive means UTC
    ],
)
def test_is_stale_rules(last_success: object, now: datetime, expected: bool) -> None:
    assert is_stale(last_success, now=now, started_at=T0, max_age=MAX_AGE) is expected


@pytest.mark.parametrize(("path", "key"), [("/", "index.html"), ("/en/", "en/index.html")])
def test_first_start_serves_503_page(client: Client, path: str, key: str) -> None:
    expected = render_starting_pages()[key]
    status, headers, body = client.get(path)
    assert status == 503
    assert headers["content-type"] == "text/html; charset=utf-8"
    assert headers["retry-after"] == "60"
    assert headers["cache-control"] == "no-store"
    assert headers["content-security-policy"] == _csp()
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert body == expected

    status, headers, body = client.request("HEAD", path)
    assert status == 503
    assert headers["retry-after"] == "60"
    assert headers["cache-control"] == "no-store"
    assert headers["content-security-policy"] == _csp()
    assert body == b""


def test_first_start_en_without_slash_redirects(client: Client) -> None:
    status, headers, _ = client.get("/en")
    assert status == 301
    assert headers["location"] == "/en/"


def test_first_start_page_disappears_once_index_exists(client: Client, out: Path) -> None:
    (out / "index.html").write_text("<p>real bg</p>")
    status, _, body = client.get("/")
    assert (status, body) == (200, b"<p>real bg</p>")
    assert client.get("/en/")[0] == 503
    (out / "en").mkdir()
    assert client.get("/en/")[0] == 503  # a directory without an index is still "first start"
    (out / "en" / "index.html").write_text("<p>real en</p>")
    status, _, body = client.get("/en/")
    assert (status, body) == (200, b"<p>real en</p>")
    assert client.get("/en")[0] == 301


@pytest.mark.parametrize("path", ["/index.html", "/missing.html", "/en/index.html"])
def test_first_start_does_not_affect_other_paths(client: Client, path: str) -> None:
    assert client.get(path)[0] == 404
    assert client.get("/healthz")[0] == 503

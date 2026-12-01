import hashlib
import json
import os
from pathlib import Path

import httpx
import pytest

from lzcc import __version__
from lzcc.fetch import Fetcher, FetchError, FetchResult, atomic_write, build_user_agent

URL = "https://www.contestcalendar.com/fivewkcal.php"
UA = "lz-contest-calendar/x (N0CALL; +https://example.org)"
ROOT = Path(__file__).parents[1]


def make_fetcher(tmp_path: Path, handler) -> tuple[Fetcher, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(recording))
    return Fetcher(client, tmp_path, user_agent=UA), seen


def ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        content="<p>Контест</p>".encode(),
        headers={
            "ETag": '"abc"',
            "Last-Modified": "Mon, 30 Nov 2026 12:00:00 GMT",
            "Content-Type": "text/html; charset=UTF-8",
        },
    )


def test_user_agent_header_is_the_configured_one(tmp_path: Path) -> None:
    fetcher, seen = make_fetcher(tmp_path, ok)
    fetcher.get(URL)
    assert seen[0].headers["User-Agent"] == UA


def test_build_user_agent_format() -> None:
    assert (
        build_user_agent("LZ3RBS", "https://lz3rbs.com")
        == f"lz-contest-calendar/{__version__} (LZ3RBS; +https://lz3rbs.com)"
    )


def test_source_has_no_hardcoded_operator() -> None:
    files = [p for d in ("src/lzcc", "templates") for p in (ROOT / d).rglob("*") if p.is_file()]
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        assert "lz3rbs" not in text, path


def test_200_returns_text_and_stores_body_and_meta(tmp_path: Path) -> None:
    fetcher, _ = make_fetcher(tmp_path, ok)
    result = fetcher.get(URL)
    assert result == FetchResult(text="<p>Контест</p>", from_cache=False, error=None)
    stem = hashlib.sha256(URL.encode("utf-8")).hexdigest()
    body = tmp_path / "raw" / f"{stem}.html"
    meta = json.loads((tmp_path / "raw" / f"{stem}.json").read_text(encoding="utf-8"))
    assert body.read_text(encoding="utf-8") == "<p>Контест</p>"
    assert meta["etag"] == '"abc"'
    assert meta["last_modified"] == "Mon, 30 Nov 2026 12:00:00 GMT"
    assert meta["status"] == 200
    assert meta["fetched_at"]


def test_second_call_sends_conditional_headers(tmp_path: Path) -> None:
    fetcher, seen = make_fetcher(tmp_path, ok)
    fetcher.get(URL)
    fetcher.get(URL)
    assert "If-None-Match" not in seen[0].headers
    assert seen[1].headers["If-None-Match"] == '"abc"'
    assert seen[1].headers["If-Modified-Since"] == "Mon, 30 Nov 2026 12:00:00 GMT"
    assert seen[1].headers["User-Agent"] == UA


def test_304_returns_cached_body(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "If-None-Match" in request.headers:
            return httpx.Response(304)
        return ok(request)

    fetcher, _ = make_fetcher(tmp_path, handler)
    fetcher.get(URL)
    result = fetcher.get(URL)
    assert result == FetchResult(text="<p>Контест</p>", from_cache=True, error=None)


def test_304_keeps_validators_for_next_call(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "If-None-Match" in request.headers:
            return httpx.Response(304)
        return ok(request)

    fetcher, seen = make_fetcher(tmp_path, handler)
    fetcher.get(URL)
    fetcher.get(URL)
    fetcher.get(URL)
    assert seen[2].headers["If-None-Match"] == '"abc"'


@pytest.mark.parametrize("failure", ["transport", "500"])
def test_failure_with_cache_returns_cached_body_and_error(tmp_path: Path, failure: str) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return ok(request)
        if failure == "transport":
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(500, text="oops")

    fetcher, _ = make_fetcher(tmp_path, handler)
    fetcher.get(URL)
    result = fetcher.get(URL)
    assert result.text == "<p>Контест</p>"
    assert result.from_cache is True
    assert result.error


@pytest.mark.parametrize("failure", ["transport", "500"])
def test_failure_without_cache_raises(tmp_path: Path, failure: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if failure == "transport":
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(500, text="oops")

    fetcher, _ = make_fetcher(tmp_path, handler)
    with pytest.raises(FetchError):
        fetcher.get(URL)


def test_failed_fetch_does_not_overwrite_cache(tmp_path: Path) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return ok(request) if calls["n"] == 1 else httpx.Response(503)

    fetcher, _ = make_fetcher(tmp_path, handler)
    fetcher.get(URL)
    fetcher.get(URL)
    assert fetcher.get(URL).text == "<p>Контест</p>"


def test_atomic_write_writes_content_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "out.bin"
    atomic_write(target, b"one")
    atomic_write(target, b"two")
    assert target.read_bytes() == b"two"
    assert [p.name for p in tmp_path.iterdir()] == ["out.bin"]


def test_atomic_write_cleans_temp_when_replace_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "out.bin"
    target.write_bytes(b"old")

    def broken(src: str, dst: str) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError):
        atomic_write(target, b"new")
    assert [p.name for p in tmp_path.iterdir()] == ["out.bin"]
    assert target.read_bytes() == b"old"


def test_atomic_write_missing_directory_raises_without_leftovers(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        atomic_write(tmp_path / "missing" / "out.bin", b"x")
    assert list(tmp_path.iterdir()) == []

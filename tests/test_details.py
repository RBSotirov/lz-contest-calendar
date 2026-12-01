import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from conftest import load_fixture
from lzcc.details import DetailStore, RateLimiter, Source
from lzcc.fetch import Fetcher
from lzcc.parse import parse_details

WEEK = 7 * 24 * 3600


class FakeTime:
    """Fake clock whose sleep advances it and records every requested duration."""

    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_store(
    tmp_path: Path, handler=None, time: FakeTime | None = None, **kwargs
) -> tuple[DetailStore, FakeTime, list[httpx.Request]]:
    time = time or FakeTime()
    seen: list[httpx.Request] = []

    def default(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=load_fixture("details_681.html").encode("utf-8"))

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return (handler or default)(request)

    fetcher = Fetcher(
        httpx.Client(transport=httpx.MockTransport(recording)),
        tmp_path,
        user_agent="lz-contest-calendar/x (N0CALL; +https://example.org)",
    )
    limiter = RateLimiter(clock=time.clock, sleep=time.sleep)
    store = DetailStore(fetcher, tmp_path, time.clock, limiter, **kwargs)
    return store, time, seen


def fail(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("boom")


def test_rate_limiter_first_request_never_sleeps() -> None:
    time = FakeTime()
    RateLimiter(clock=time.clock, sleep=time.sleep).wait()
    assert time.sleeps == []


def test_rate_limiter_sleeps_only_the_remainder() -> None:
    time = FakeTime()
    limiter = RateLimiter(clock=time.clock, sleep=time.sleep)
    limiter.wait()
    time.now += 0.5
    limiter.wait()
    assert time.sleeps == [1.5]


def test_rate_limiter_no_sleep_when_interval_already_elapsed() -> None:
    time = FakeTime()
    limiter = RateLimiter(clock=time.clock, sleep=time.sleep)
    limiter.wait()
    time.now += 2.0
    limiter.wait()
    assert time.sleeps == []


def test_fetch_stores_entry_and_parses(tmp_path: Path) -> None:
    store, time, seen = make_store(tmp_path)
    details, source = store.get("681")
    assert source is Source.FETCHED
    assert details == parse_details(load_fixture("details_681.html"))
    assert str(seen[0].url) == "https://www.contestcalendar.com/contestdetails.php?ref=681"
    entry = json.loads((tmp_path / "details" / "681.json").read_text(encoding="utf-8"))
    assert entry == {"fetched_at": time.now, "html": load_fixture("details_681.html")}
    assert store.requests_this_refresh == 1


@pytest.mark.parametrize("bad_id", ["", "1" * 300, "12a", "../1"])
def test_invalid_id_is_rejected_before_any_path_is_built(tmp_path: Path, bad_id: str) -> None:
    store, _, seen = make_store(tmp_path)
    with pytest.raises(ValueError):
        store.get(bad_id)
    assert seen == []


def test_fresh_cache_makes_zero_requests(tmp_path: Path) -> None:
    store, time, seen = make_store(tmp_path)
    store.get("681")
    seen.clear()
    time.now += 3600
    details, source = store.get("681")
    assert source is Source.CACHE
    assert details == parse_details(load_fixture("details_681.html"))
    assert seen == []
    assert store.requests_this_refresh == 1


def test_expiry_boundary_seven_days_minus_one_second_is_fresh(tmp_path: Path) -> None:
    store, time, seen = make_store(tmp_path)
    store.get("681")
    seen.clear()
    time.now += WEEK - 1
    assert store.get("681")[1] is Source.CACHE
    assert seen == []


def test_expiry_boundary_exactly_seven_days_is_expired(tmp_path: Path) -> None:
    store, time, seen = make_store(tmp_path)
    store.get("681")
    seen.clear()
    time.now += WEEK
    _, source = store.get("681")
    assert source is Source.FETCHED
    assert len(seen) == 1


def test_custom_ttl(tmp_path: Path) -> None:
    store, time, seen = make_store(tmp_path, ttl=timedelta(hours=1))
    store.get("681")
    time.now += 3600
    assert store.get("681")[1] is Source.FETCHED


def test_consecutive_fetches_are_rate_limited(tmp_path: Path) -> None:
    store, time, _ = make_store(tmp_path)
    store.get("681")
    time.now += 0.5
    store.get("562")
    assert time.sleeps == [1.5]


def test_request_cap_blocks_the_101st_request(tmp_path: Path) -> None:
    store, _, seen = make_store(tmp_path, max_requests=100)
    sources = [store.get(str(i))[1] for i in range(1, 102)]
    assert sources[:100] == [Source.FETCHED] * 100
    assert sources[100] is Source.NONE
    assert len(seen) == 100
    assert store.requests_this_refresh == 100


def test_budget_resets_per_refresh(tmp_path: Path) -> None:
    store, _, seen = make_store(tmp_path, max_requests=100)
    for i in range(1, 102):
        store.get(str(i))
    store.start_refresh()
    assert store.requests_this_refresh == 0
    assert store.get("101")[1] is Source.FETCHED
    assert len(seen) == 101


def test_exhausted_budget_returns_stale_entry(tmp_path: Path) -> None:
    store, time, seen = make_store(tmp_path, max_requests=1)
    store.get("681")
    time.now += WEEK + 1
    seen.clear()
    details, source = store.get("681")
    assert source is Source.STALE
    assert details == parse_details(load_fixture("details_681.html"))
    assert seen == []


def test_fetch_error_with_expired_entry_is_stale(tmp_path: Path) -> None:
    ok_store, time, _ = make_store(tmp_path)
    ok_store.get("681")
    time.now += WEEK + 1
    failing, _, seen = make_store(tmp_path, fail, time)
    details, source = failing.get("681")
    assert source is Source.STALE
    assert details == parse_details(load_fixture("details_681.html"))
    assert len(seen) == 1


def test_fetch_error_without_entry_is_none(tmp_path: Path) -> None:
    store, _, seen = make_store(tmp_path, fail)
    assert store.get("681") == (None, Source.NONE)
    assert len(seen) == 1
    assert not (tmp_path / "details" / "681.json").exists()


def test_http_error_status_is_none(tmp_path: Path) -> None:
    store, _, _ = make_store(tmp_path, lambda r: httpx.Response(500))
    assert store.get("681") == (None, Source.NONE)


def test_corrupt_cache_entry_is_ignored(tmp_path: Path) -> None:
    store, _, _ = make_store(tmp_path)
    (tmp_path / "details").mkdir()
    (tmp_path / "details" / "681.json").write_text("{not json", encoding="utf-8")
    assert store.get("681")[1] is Source.FETCHED


@pytest.mark.parametrize("bad", ["../x", "1/2", "", "abc", "12a", "1\n", "../../etc/passwd", "١٢"])
def test_unsafe_ids_raise_before_touching_disk(tmp_path: Path, bad: str) -> None:
    store, _, seen = make_store(tmp_path)
    with pytest.raises(ValueError):
        store.get(bad)
    assert seen == []
    assert list(tmp_path.rglob("*")) == []

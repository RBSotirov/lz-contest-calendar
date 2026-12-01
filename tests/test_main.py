import json
import logging
import os
import threading
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from conftest import FIXTURE_NOW, load_fixture
from lzcc.details import DetailStore, RateLimiter
from lzcc.fetch import Fetcher
from lzcc.main import (
    FIVEWK_URL,
    WEEKLY_URL,
    ConfigError,
    Settings,
    load_settings,
    refresh_once,
    run,
)

TOKEN = "Tok3n_" + "abcdefghij-" * 3
EXAMPLE_CONFIG = Path(__file__).parents[1] / "config.example.yaml"
PAGES = {
    "/fivewkcal.php": "fivewkcal.html",
    "/weeklycont.php": "weeklycont.html",
}
# The fixture set has no weekly entry for contests 699 and 199, so they need a detail page.
OPERATOR_YAML = "operator:\n  callsign: LZ3RBS\n  contact_url: https://lz3rbs.com\n"
DETAIL_FIXTURES = {"699": "details_562.html", "199": "details_194.html"}


class Site:
    """A fake contestcalendar.com serving the saved fixtures and counting requests."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if self.status != 200:
            return httpx.Response(self.status)
        name = PAGES.get(request.url.path)
        if request.url.path == "/contestdetails.php":
            ref = request.url.params.get("ref")
            name = DETAIL_FIXTURES.get(ref or "")
        if name is None:
            return httpx.Response(404)
        return httpx.Response(200, text=load_fixture(name))

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def make_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "ICS_TOKEN": TOKEN,
        "OUTPUT_DIR": str(tmp_path / "public"),
        "CACHE_DIR": str(tmp_path / "cache"),
    }
    env.update(overrides)
    return env


def make_settings(tmp_path: Path, **env: str) -> Settings:
    return load_settings(make_env(tmp_path, **env), EXAMPLE_CONFIG)


def make_parts(settings: Settings, site: Site) -> tuple[Fetcher, DetailStore]:
    fetcher = Fetcher(site.client(), settings.cache_dir, user_agent=settings.user_agent)
    store = DetailStore(
        fetcher,
        settings.cache_dir,
        lambda: FIXTURE_NOW.timestamp(),
        RateLimiter(clock=lambda: 0.0, sleep=lambda seconds: None),
    )
    return fetcher, store


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# --- settings ---------------------------------------------------------------------------------


def test_example_config_loads_with_defaults(tmp_path: Path) -> None:
    settings = load_settings({"ICS_TOKEN": TOKEN}, EXAMPLE_CONFIG)
    assert settings.output_dir == Path("/data/public")
    assert settings.cache_dir == Path("/data/cache")
    assert settings.port == 8090
    assert settings.refresh_hours == 6
    assert settings.filters.days_ahead == 35
    assert settings.display["timezone"] == "Europe/Sofia"
    assert settings.user_agent.endswith("(LZ3RBS; +https://lz3rbs.com)")
    assert TOKEN not in repr(settings)


def test_env_overrides(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, PORT="9000")
    assert settings.port == 9000
    assert settings.output_dir == tmp_path / "public"


def test_refresh_hours_below_minimum_is_clamped(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(OPERATOR_YAML + "refresh_hours: 1\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        settings = load_settings({"ICS_TOKEN": TOKEN}, config)
    assert settings.refresh_hours == 3
    assert "refresh_hours" in caplog.text


@pytest.mark.parametrize("token", [None, "", "short", "a" * 31, "b" * 31 + "/", "c" * 31 + " "])
def test_bad_token_is_rejected_without_echoing_it(token: str | None) -> None:
    env = {} if token is None else {"ICS_TOKEN": token}
    with pytest.raises(ConfigError) as info:
        load_settings(env, EXAMPLE_CONFIG)
    if token:
        assert token not in str(info.value)
    assert "ICS_TOKEN" in str(info.value)


def test_invalid_regex_in_config_is_rejected(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(OPERATOR_YAML + "exclude:\n  name_patterns: ['(unclosed']\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid regex"):
        load_settings({"ICS_TOKEN": TOKEN}, config)


def load_operator(tmp_path: Path, yaml_text: str) -> Settings:
    config = tmp_path / "config.yaml"
    config.write_text(yaml_text, encoding="utf-8")
    return load_settings({"ICS_TOKEN": TOKEN}, config)


def operator_yaml(callsign: str | None = "LZ3RBS", contact_url: str | None = "https://lz3rbs.com") -> str:
    lines = ["operator:"]
    if callsign is not None:
        lines.append(f"  callsign: {callsign}")
    if contact_url is not None:
        lines.append(f"  contact_url: {contact_url}")
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    ("yaml_text", "key"),
    [
        ("refresh_hours: 6\n", "operator.callsign"),
        ("operator: {contact_url: 'https://x.org'}\n", "operator.callsign"),
        ("operator: {callsign: '', contact_url: 'https://x.org'}\n", "operator.callsign"),
        ("operator: {callsign: 123, contact_url: 'https://x.org'}\n", "operator.callsign"),
        ("operator: {callsign: LZ3RBS}\n", "operator.contact_url"),
        ("operator: {callsign: LZ3RBS, contact_url: ''}\n", "operator.contact_url"),
    ],
)
def test_operator_is_required(tmp_path: Path, yaml_text: str, key: str) -> None:
    with pytest.raises(ConfigError) as info:
        load_operator(tmp_path, yaml_text)
    assert key in str(info.value)
    assert "required" in str(info.value)


def test_operator_must_be_a_mapping(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="'operator' must be a mapping"):
        load_operator(tmp_path, "operator: LZ3RBS\n")


@pytest.mark.parametrize(
    ("callsign", "contact_url", "key"),
    [
        ("'LZ 3RBS'", None, "operator.callsign"),
        ("'LZ3RBS;x'", None, "operator.callsign"),
        ("L", None, "operator.callsign"),
        (None, "ftp://x", "operator.contact_url"),
        (None, "'https://a b'", "operator.contact_url"),
        (None, "'https://x)(y'", "operator.contact_url"),
        (None, "'mailto:nobody'", "operator.contact_url"),
        (None, "'https://'", "operator.contact_url"),
        (None, "'https://пример.bg'", "operator.contact_url"),
        (None, "'https://lz3rbs.com/контакт'", "operator.contact_url"),
        (None, "'mailto:op@пример.bg'", "operator.contact_url"),
        (None, "'mailto:@'", "operator.contact_url"),
        (None, "'mailto:x@'", "operator.contact_url"),
    ],
)
def test_operator_values_are_validated(tmp_path: Path, callsign: str | None, contact_url: str | None, key: str) -> None:
    yaml_text = operator_yaml(callsign or "LZ3RBS", contact_url or "https://lz3rbs.com")
    with pytest.raises(ConfigError) as info:
        load_operator(tmp_path, yaml_text)
    assert key in str(info.value)


def test_valid_operator_values_are_normalised(tmp_path: Path) -> None:
    settings = load_operator(tmp_path, operator_yaml("lz3rbs/p", "mailto:op@example.org"))
    assert settings.user_agent.endswith("(LZ3RBS/P; +mailto:op@example.org)")


def test_main_refuses_to_start_without_operator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import lzcc.main as main_module

    config = tmp_path / "config.yaml"
    config.write_text("refresh_hours: 6\n", encoding="utf-8")
    monkeypatch.setattr(os, "environ", {"ICS_TOKEN": TOKEN, "CONFIG_FILE": str(config)})

    def must_not_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("run() must not be called")

    monkeypatch.setattr(main_module, "run", must_not_run)
    assert main_module.main() == 2
    assert "error: config: operator.callsign" in capsys.readouterr().err


def test_missing_config_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="config file"):
        load_settings({"ICS_TOKEN": TOKEN}, tmp_path / "absent.yaml")


# --- refresh ----------------------------------------------------------------------------------


def test_refresh_writes_all_outputs(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    site = Site()
    fetcher, store = make_parts(settings, site)

    status = refresh_once(settings, fetcher, store, FIXTURE_NOW)

    # Every other contest has a usable 8-day entry and costs no detail request.
    detail_requests = [u for u in site.requests if "contestdetails.php" in u]
    assert sorted(u.rsplit("=", 1)[1] for u in detail_requests) == ["199", "699"]
    out = settings.output_dir
    for relative in ("index.html", "en/index.html", "status.json", f"{TOKEN}/contests.ics"):
        assert (out / relative).is_file(), relative
    assert status.last_error is None
    assert status.last_success == "2026-11-30T12:01:52Z"
    assert dict(status.counts) == read_json(out / "status.json")["counts"]
    counts = status.counts
    assert counts["listed"] == 8
    assert 0 < counts["after_cheap_filters"] <= counts["listed"]
    assert 0 < counts["included"] <= counts["after_cheap_filters"]
    assert counts["needs_review"] <= counts["included"]
    assert counts["parse_warnings"] == 0
    assert counts["details_fetched"] == 2
    assert set(status.sources) == {FIVEWK_URL, WEEKLY_URL}
    assert not any(info["error"] for info in status.sources.values())
    ics = (out / TOKEN / "contests.ics").read_text(encoding="utf-8")
    assert ics.count("BEGIN:VEVENT") >= counts["included"]


def test_second_refresh_uses_detail_cache(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    first = refresh_once(settings, fetcher, store, FIXTURE_NOW)
    second = refresh_once(settings, fetcher, store, FIXTURE_NOW + timedelta(hours=6))
    assert first.counts["details_fetched"] > 0
    assert second.counts["details_fetched"] == 0
    assert second.counts["details_from_cache"] == first.counts["details_fetched"]


def test_token_only_appears_in_the_ics_path(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW)

    out = settings.output_dir
    assert sorted(p.name for p in out.rglob("contests.ics")) == ["contests.ics"]
    assert (out / TOKEN / "contests.ics").is_file()
    for relative in ("index.html", "en/index.html", "status.json"):
        assert TOKEN not in (out / relative).read_text(encoding="utf-8")
    assert not (out / "contests.ics").exists()


def test_source_error_falls_back_to_cache_and_is_recorded(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW)
    ics_before = (settings.output_dir / TOKEN / "contests.ics").read_bytes()

    broken_fetcher, broken_store = make_parts(settings, Site(status=500))
    status = refresh_once(settings, broken_fetcher, broken_store, FIXTURE_NOW)

    assert all(info["from_cache"] and info["error"] == "HTTP 500" for info in status.sources.values())
    assert status.last_error is not None and "HTTP 500" in status.last_error
    assert status.last_success == "2026-11-30T12:01:52Z"
    written = read_json(settings.output_dir / "status.json")
    assert written["last_error"] == status.last_error
    assert (settings.output_dir / TOKEN / "contests.ics").read_bytes() == ics_before


def test_failure_without_cache_keeps_previous_outputs(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW)
    snapshot = {p: p.read_bytes() for p in settings.output_dir.rglob("*") if p.is_file()}
    previous = read_json(settings.output_dir / "status.json")

    cold = Settings(**{**settings.__dict__, "cache_dir": tmp_path / "empty-cache"})
    cold_fetcher, cold_store = make_parts(cold, Site(status=503))
    status = refresh_once(cold, cold_fetcher, cold_store, FIXTURE_NOW + timedelta(hours=6))

    assert status.last_error is not None and "503" in status.last_error
    for path, body in snapshot.items():
        if path.name != "status.json":
            assert path.read_bytes() == body, path
    written = read_json(settings.output_dir / "status.json")
    assert written["last_error"] == status.last_error
    assert written["last_success"] == previous["last_success"]
    assert written["counts"] == previous["counts"]


def test_status_json_has_stale_false_after_success(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    status = refresh_once(settings, fetcher, store, FIXTURE_NOW)

    assert status.stale is False
    written = read_json(settings.output_dir / "status.json")
    assert written["stale"] is False
    assert list(written).index("stale") == list(written).index("last_success") + 1


@pytest.mark.parametrize(("extra", "expected"), [(timedelta(minutes=1), True), (-timedelta(hours=1), False)])
def test_status_json_stale_true_when_failing_long_enough(tmp_path: Path, extra: timedelta, expected: bool) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW, started_at=FIXTURE_NOW)

    failing_at = FIXTURE_NOW + timedelta(hours=2 * settings.refresh_hours) + extra
    cold = Settings(**{**settings.__dict__, "cache_dir": tmp_path / "empty-cache"})
    cold_fetcher, cold_store = make_parts(cold, Site(status=500))
    status = refresh_once(cold, cold_fetcher, cold_store, failing_at, started_at=FIXTURE_NOW)

    assert status.last_error is not None
    assert status.stale is expected
    assert read_json(settings.output_dir / "status.json")["stale"] is expected


def test_source_error_fallback_recomputes_stale(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW, started_at=FIXTURE_NOW)

    late = FIXTURE_NOW + timedelta(hours=2 * settings.refresh_hours, minutes=1)
    broken_fetcher, broken_store = make_parts(settings, Site(status=500))
    status = refresh_once(settings, broken_fetcher, broken_store, late, started_at=FIXTURE_NOW)

    assert status.last_success == "2026-11-30T12:01:52Z"
    assert status.stale is True
    assert read_json(settings.output_dir / "status.json")["stale"] is True


def test_token_rotation_removes_only_old_ics_directories(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW)
    out = settings.output_dir
    old_token = TOKEN
    keep = out / "other"
    keep.mkdir()
    (keep / "contests.ics").write_text("x")
    (keep / "notes.txt").write_text("x")

    new_token = "N" + TOKEN[1:].swapcase()
    rotated = make_settings(tmp_path, ICS_TOKEN=new_token)
    refresh_once(rotated, fetcher, store, FIXTURE_NOW)

    assert not (out / old_token).exists()
    assert (out / new_token / "contests.ics").is_file()
    assert (keep / "notes.txt").is_file()
    assert (out / "index.html").is_file() and (out / "en" / "index.html").is_file()
    assert (out / "status.json").is_file()


def test_rotated_feed_with_leftover_temp_file_is_still_removed(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW)
    (settings.output_dir / TOKEN / ".contests.ics.1234.tmp").write_text("x")

    new_token = "N" + TOKEN[1:].swapcase()
    refresh_once(make_settings(tmp_path, ICS_TOKEN=new_token), fetcher, store, FIXTURE_NOW)

    assert not (settings.output_dir / TOKEN).exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
def test_unreadable_directory_does_not_fail_the_refresh(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    blocked = settings.output_dir / "lost+found"
    blocked.mkdir(parents=True)
    blocked.chmod(0)
    try:
        status = refresh_once(settings, fetcher, store, FIXTURE_NOW)
    finally:
        blocked.chmod(0o700)
    assert status.last_error is None
    assert read_json(settings.output_dir / "status.json")["last_error"] is None


def test_write_failure_never_publishes_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import lzcc.main as main_module

    real_write = main_module.atomic_write

    def failing_write(path: Path, data: bytes) -> None:
        if TOKEN in str(path):
            raise PermissionError(13, "Permission denied", str(path))
        real_write(path, data)

    monkeypatch.setattr(main_module, "atomic_write", failing_write)
    settings = make_settings(tmp_path)
    fetcher, store = make_parts(settings, Site())
    with caplog.at_level(logging.ERROR):
        status = refresh_once(settings, fetcher, store, FIXTURE_NOW)

    assert status.last_error is not None and "PermissionError" in status.last_error
    assert TOKEN not in (settings.output_dir / "status.json").read_text(encoding="utf-8")
    assert TOKEN not in caplog.text


# --- run --------------------------------------------------------------------------------------


def test_startup_with_fresh_cache_makes_no_requests(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, PORT="0")
    fetcher, store = make_parts(settings, Site())
    refresh_once(settings, fetcher, store, FIXTURE_NOW)
    for meta in (settings.cache_dir / "raw").glob("*.json"):
        data = read_json(meta)
        data["fetched_at"] = FIXTURE_NOW.isoformat()
        meta.write_text(json.dumps(data), encoding="utf-8")
    for path in settings.output_dir.rglob("*"):
        if path.is_file():
            path.unlink()

    site = Site()
    stop = threading.Event()
    stop.set()
    run(
        settings,
        client=site.client(),
        stop=stop,
        now_fn=lambda: FIXTURE_NOW + timedelta(hours=1),
        install_signal_handlers=False,
    )

    assert site.requests == []
    out = settings.output_dir
    assert (out / "index.html").is_file() and (out / TOKEN / "contests.ics").is_file()
    status = read_json(out / "status.json")
    assert status["last_error"] is None
    assert all(info["error"] is None for info in status["sources"].values())
    assert TOKEN not in json.dumps(status)


def test_startup_without_cache_writes_placeholder_status(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, PORT="0")
    site = Site()
    stop = threading.Event()
    stop.set()
    run(settings, client=site.client(), stop=stop, install_signal_handlers=False)

    assert site.requests == []
    placeholder = read_json(settings.output_dir / "status.json")
    assert placeholder["last_refresh"] is None
    assert placeholder["stale"] is False  # test_placeholder_status_is_not_stale
    assert not list(settings.output_dir.rglob("index.html"))  # the first-start page is served from memory


def test_interrupted_rate_limit_sleep_sends_no_request(tmp_path: Path) -> None:
    # The sleep used by run() raises when `stop` is set, so no detail request follows it.
    from lzcc.main import RefreshInterrupted

    settings = make_settings(tmp_path)
    site = Site()
    fetcher = Fetcher(site.client(), settings.cache_dir, user_agent=settings.user_agent)

    def interrupted(seconds: float) -> None:
        raise RefreshInterrupted

    ticks = iter(range(100))
    store = DetailStore(
        fetcher,
        settings.cache_dir,
        lambda: FIXTURE_NOW.timestamp(),
        RateLimiter(clock=lambda: next(ticks) * 0.1, sleep=interrupted),
    )
    store._limiter.wait()  # arms the limiter, as the first request would
    with pytest.raises(RefreshInterrupted):
        store.get("699")
    assert site.requests == []

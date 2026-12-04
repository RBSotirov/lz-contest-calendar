"""Configuration, wiring and the refresh loop; the only module that imports all the others.

Decisions documented here (the SPEC leaves them open):

* ``CONFIG_FILE`` (default ``/config/config.yaml``) is an added environment variable so the program
  can be run locally without the container's mount path.
* The 8-day page carries no contest ID, so it is joined to the 5-week list with ``join_weekly``. A
  joined entry that has both a mode and a band is used without a request and without consulting
  the detail cache (it is at least as fresh); every other contest goes through ``DetailStore``.
* ``last_success`` advances only when both source pages were fetched or revalidated; a refresh that
  fell back to the raw cache still rebuilds the outputs but records the source errors in
  ``last_error`` and leaves ``last_success`` alone.
* An offline rebuild at startup (fresh 5-week cache) leaves ``last_success`` as it was.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import yaml

from lzcc.details import DetailStore, RateLimiter, Source
from lzcc.extra import DEFAULT_PATH, load_extra_contests, name_key
from lzcc.fetch import Fetcher, FetchError, atomic_write, build_user_agent
from lzcc.filters import FilterConfig, build_filter_config, cheap_filter, detail_filter, manual_tags
from lzcc.ics import build_ics
from lzcc.parse import (
    Contest,
    Details,
    Listed,
    Occurrence,
    ParseStats,
    https_url,
    join_weekly,
    parse_fivewk,
    parse_weekly_entries,
)
from lzcc.render import Footer, FooterLink, RenderStatus, render_pages
from lzcc.server import is_stale, make_server

log = logging.getLogger("lzcc")

FIVEWK_URL = "https://www.contestcalendar.com/fivewkcal.php"
WEEKLY_URL = "https://www.contestcalendar.com/weeklycont.php"

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,}")
TOKEN_RULE = "ICS_TOKEN must be at least 32 characters from A-Z, a-z, 0-9, '_' and '-'"
CALLSIGN_RE = re.compile(r"[A-Z0-9]+(/[A-Z0-9]+)*")
CALLSIGN_LENGTH = (3, 20)
MIN_REFRESH_HOURS = 3.0
STALE_FACTOR = 2
STATUS_FILE = "status.json"
ICS_FILE = "contests.ics"

DEFAULT_MODES = ("CW", "FT8", "FT4", "DIGITAL", "RTTY")
DEFAULT_BANDS = ("160m", "80m", "40m", "20m", "15m", "10m", "6m", "2m")
DEFAULT_TIMEZONE = "Europe/Sofia"
EXTRA_TAG = "LZ"
MAX_STATUS_WARNINGS = 20


class ConfigError(Exception):
    """The environment or the config file is unusable; the message never contains the token."""


@dataclass(frozen=True)
class Settings:
    ics_token: str = field(repr=False)
    output_dir: Path
    cache_dir: Path
    port: int
    user_agent: str
    refresh_hours: float
    filters: FilterConfig
    display: Mapping[str, Any]
    footer: Footer = Footer()
    extra_path: Path = DEFAULT_PATH


@dataclass(frozen=True)
class Status:
    last_refresh: str | None = None
    last_success: str | None = None
    stale: bool = False
    counts: Mapping[str, int] = field(default_factory=dict)
    sources: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    last_error: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_json(self) -> bytes:
        payload = {
            "last_refresh": self.last_refresh,
            "last_success": self.last_success,
            "stale": self.stale,
            "counts": dict(self.counts),
            "sources": {url: dict(info) for url, info in self.sources.items()},
            "last_error": self.last_error,
            "warnings": list(self.warnings),
        }
        return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


class RefreshInterrupted(Exception):
    """The stop event was set while a refresh was running."""


# --- settings ---------------------------------------------------------------------------------


def _section(config: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = config.get(key)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ConfigError(f"config: {key!r} must be a mapping")
    return value


def _string_list(value: Any, where: str, default: tuple[str, ...] = ()) -> list[str]:
    if value is None:
        return list(default)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"config: {where} must be a list of strings")
    return value


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"config: {where} must be a number")
    return float(value)


def _operator(config: Mapping[str, Any]) -> tuple[str, str]:
    """The validated, normalised `(callsign, contact_url)` that identify the operator."""
    section = _section(config, "operator")
    callsign = section.get("callsign")
    if not isinstance(callsign, str) or not callsign.strip():
        raise ConfigError(
            "config: operator.callsign is required — set it to your amateur radio callsign "
            "(it is sent in the User-Agent to contestcalendar.com)"
        )
    contact_url = section.get("contact_url")
    if not isinstance(contact_url, str) or not contact_url.strip():
        raise ConfigError(
            "config: operator.contact_url is required — a https:// or mailto: contact for the "
            "contestcalendar.com operator"
        )

    callsign = callsign.strip().upper()
    low, high = CALLSIGN_LENGTH
    if not CALLSIGN_RE.fullmatch(callsign) or not low <= len(callsign) <= high:
        raise ConfigError(
            f"config: operator.callsign {callsign!r} is not a valid callsign "
            f"(letters, digits and '/', {low}-{high} characters)"
        )

    contact_url = contact_url.strip()
    parts = urlsplit(contact_url)
    if parts.scheme in ("http", "https"):
        located = bool(parts.hostname) and contact_url.lower().startswith(f"{parts.scheme}://")
    else:
        located = re.fullmatch(r"mailto:[^@\s]+@[^@\s]+", contact_url, re.IGNORECASE) is not None
    if (
        not located
        or not contact_url.isascii()
        or any(c.isspace() or not c.isprintable() or c in "()" for c in contact_url)
    ):
        raise ConfigError(
            "config: operator.contact_url must be an http(s):// URL with a host or a mailto: "
            "address, ASCII only (punycode an IDN), without spaces or parentheses"
        )
    return callsign, contact_url


def _https_value(value: Any, where: str) -> str:
    cleaned = https_url(value) if isinstance(value, str) else None
    if cleaned is None:
        raise ConfigError(f"config: {where} must be a https:// URL with a host and no spaces")
    return cleaned


def _footer_label(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"config: {where} must be a non-empty string")
    return value.strip()


def _footer(config: Mapping[str, Any], display: Mapping[str, Any], callsign: str) -> Footer:
    """The optional QRZ link (`operator.qrz_url`) and `display.links`; everything must be https."""
    qrz_url = _section(config, "operator").get("qrz_url")
    qrz = (_https_value(qrz_url, "operator.qrz_url"), callsign) if qrz_url is not None else None
    raw_links = display.get("links")
    if raw_links is None:
        return Footer(qrz=qrz)
    if not isinstance(raw_links, list) or not all(isinstance(link, Mapping) for link in raw_links):
        raise ConfigError("config: display.links must be a list of mappings")
    links: list[FooterLink] = []
    for index, raw in enumerate(raw_links):
        where = f"display.links[{index}]"
        url = _https_value(raw.get("url"), f"{where}.url")
        label = raw.get("label")
        if not isinstance(label, Mapping):
            raise ConfigError(f"config: {where}.label must be a mapping with an 'en' text and optionally 'bg'")
        if "en" not in label:
            raise ConfigError(f"config: {where}.label.en is required (it is the fallback for every language)")
        labels = {lang: _footer_label(label[lang], f"{where}.label.{lang}") for lang in ("bg", "en") if lang in label}
        ignored = sorted(str(k) for k in label if k not in ("bg", "en"))
        if ignored:
            log.warning("config: %s.label has no UI language %s; ignored", where, ", ".join(ignored))
        links.append(FooterLink(url, labels))
    return Footer(qrz=qrz, links=tuple(links))


def _intro(raw: Any) -> dict[str, str]:
    """The validated `display.intro` as `{lang: text}`; `en` is the fallback for every language."""
    if not isinstance(raw, Mapping):
        raise ConfigError("config: display.intro must be a mapping with an 'en' text and optionally 'bg'")
    if "en" not in raw:
        raise ConfigError("config: display.intro.en is required (it is the fallback for every language)")
    intro: dict[str, str] = {}
    for lang in ("bg", "en"):
        if lang not in raw:
            continue
        value = raw[lang]
        text = " ".join(value.split()) if isinstance(value, str) else ""
        if not text:
            raise ConfigError(f"config: display.intro.{lang} must be a non-empty string")
        intro[lang] = text
    ignored = sorted(str(k) for k in raw if k not in ("bg", "en"))
    if ignored:
        log.warning("config: display.intro has no UI language %s; ignored", ", ".join(ignored))
    return intro


def load_settings(env: Mapping[str, str], config_path: Path) -> Settings:
    """Build `Settings` from the environment and the YAML file at `config_path`."""
    token = env.get("ICS_TOKEN", "")
    if not token:
        raise ConfigError(f"ICS_TOKEN is required. {TOKEN_RULE}")
    if not TOKEN_RE.fullmatch(token):
        raise ConfigError(f"ICS_TOKEN is invalid (length {len(token)}). {TOKEN_RULE}")

    try:
        port = int(env.get("PORT", "8090"))
    except ValueError:
        raise ConfigError("PORT must be an integer") from None

    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read config file {config_path}: {exc.strerror}") from None
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from None
    if config is None:
        config = {}
    if not isinstance(config, Mapping):
        raise ConfigError(f"config file {config_path} must contain a mapping")

    callsign, contact_url = _operator(config)

    refresh_hours = _number(config.get("refresh_hours", 6), "refresh_hours")
    if refresh_hours < MIN_REFRESH_HOURS:
        log.warning("refresh_hours %s is below the minimum; using %s", refresh_hours, MIN_REFRESH_HOURS)
        refresh_hours = MIN_REFRESH_HOURS

    tags = _section(config, "tags").get("manual") or []
    if not isinstance(tags, list) or not all(isinstance(t, Mapping) for t in tags):
        raise ConfigError("config: tags.manual must be a list of mappings")
    try:
        filters = build_filter_config(
            int(_number(_section(config, "window").get("days_ahead", 35), "window.days_ahead")),
            _string_list(_section(config, "modes").get("include"), "modes.include", DEFAULT_MODES),
            _string_list(_section(config, "bands").get("include"), "bands.include", DEFAULT_BANDS),
            _string_list(_section(config, "exclude").get("name_patterns"), "exclude.name_patterns"),
            _string_list(_section(config, "include").get("always"), "include.always"),
            tags,
        )
    except ValueError as exc:
        raise ConfigError(f"config: {exc}") from None

    display = dict(_section(config, "display"))
    display.setdefault("timezone", DEFAULT_TIMEZONE)
    try:
        ZoneInfo(str(display["timezone"]))
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"config: unknown display.timezone {display['timezone']!r}") from None

    footer = _footer(config, display, callsign)
    display.pop("links", None)  # the footer is the single source of truth for the links
    if "intro" in display:
        display["intro"] = _intro(display["intro"])

    return Settings(
        ics_token=token,
        output_dir=Path(env.get("OUTPUT_DIR", "/data/public")),
        cache_dir=Path(env.get("CACHE_DIR", "/data/cache")),
        port=port,
        user_agent=build_user_agent(callsign, contact_url),
        refresh_hours=refresh_hours,
        filters=filters,
        display=display,
        footer=footer,
    )


def load_settings_from_env(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    return load_settings(env, Path(env.get("CONFIG_FILE", "/config/config.yaml")))


# --- status -----------------------------------------------------------------------------------


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_status(output_dir: Path) -> Status:
    """The status written by an earlier run, or an empty one if absent or unreadable."""
    try:
        data = json.loads((output_dir / STATUS_FILE).read_text(encoding="utf-8"))
        return Status(
            last_refresh=data.get("last_refresh"),
            last_success=data.get("last_success"),
            stale=bool(data.get("stale", False)),
            counts=data.get("counts") or {},
            sources=data.get("sources") or {},
            last_error=data.get("last_error"),
            warnings=[w for w in data.get("warnings") or [] if isinstance(w, str)],
        )
    except (OSError, ValueError, AttributeError):
        return Status()


def stale_after(settings: Settings) -> timedelta:
    """How long the calendar may go without a successful refresh before it counts as stale."""
    return timedelta(hours=STALE_FACTOR * settings.refresh_hours)


def write_placeholder_status(output_dir: Path) -> None:
    """Make `/healthz` answer 200 before the first refresh; an earlier status is kept."""
    output_dir.mkdir(parents=True, exist_ok=True)
    if not (output_dir / STATUS_FILE).exists():
        atomic_write(output_dir / STATUS_FILE, Status().to_json())


# --- refresh ----------------------------------------------------------------------------------


def _earliest(item: Listed) -> tuple[datetime, str]:
    return min(w.start for w in item.windows), item.id


def _resolve_details(
    listed: list[Listed],
    weekly: Mapping[str, Details],
    settings: Settings,
    store: DetailStore,
    stop: threading.Event | None,
) -> tuple[list[Contest], dict[str, int]]:
    counts = {"details_fetched": 0, "details_from_cache": 0}
    contests: list[Contest] = []
    # Earliest first, so the request cap leaves the far-future contests without details.
    for item in sorted(listed, key=_earliest):
        if stop is not None and stop.is_set():
            raise RefreshInterrupted
        details = weekly.get(item.id)
        if details is None or not (details.modes_raw and details.bands_raw):
            details, source = store.get(item.id)
            if source is Source.FETCHED:
                counts["details_fetched"] += 1
            elif source is Source.CACHE:
                counts["details_from_cache"] += 1
        contest = detail_filter(item, details, settings.filters)
        if contest is not None:
            contests.append(contest)
    return contests, counts


def _merge_extras(contests: list[Contest], settings: Settings, now: datetime) -> tuple[list[Contest], int, list[str]]:
    """Add the curated extras to the WA7BNM contests.

    Returns the merged list, the number of extras loaded (before any filtering) and the warnings.
    Extras respect the time window and `exclude.name_patterns` (stage 1) but skip the mode/band
    stage. An extra that matches a WA7BNM occurrence (same start, name equal ignoring case and
    punctuation) is dropped and only contributes its notes to the WA7BNM contest.
    """
    loaded = load_extra_contests(settings.extra_path, now)
    cfg = settings.filters
    by_id = {c.id: c for c in loaded.contests}
    listed = [Listed(c.id, c.name, c.windows) for c in loaded.contests]
    merged = list(contests)
    twins = {(name_key(c.name), w.start): i for i, c in enumerate(merged) for w in c.windows}
    for item in cheap_filter(listed, cfg, now):
        extra = replace(by_id[item.id], windows=item.windows)
        twin = next((twins[key] for w in extra.windows if (key := (name_key(extra.name), w.start)) in twins), None)
        if twin is None:
            tags = tuple(dict.fromkeys((EXTRA_TAG, *manual_tags(extra.name, cfg))))
            merged.append(replace(extra, tags=tags))
        elif extra.notes:
            notes = "\n".join(filter(None, (merged[twin].notes, extra.notes)))
            merged[twin] = replace(merged[twin], notes=notes)
    return merged, len(loaded.contests), loaded.warnings[:MAX_STATUS_WARNINGS]


def _remove_stale_feeds(output_dir: Path, token: str) -> None:
    """Delete top-level directories holding only `contests.ics` (feeds of a rotated token).

    Best effort: an unreadable or undeletable directory is logged (type only, the path may hold an
    old token) and skipped, so it never turns a finished refresh into a failure. Dot-files (leftover
    atomic-write temporaries) do not keep a feed directory alive.
    """
    for child in output_dir.iterdir():
        try:
            if child.name == token or child.is_symlink() or not child.is_dir():
                continue
            if {p.name for p in child.iterdir() if not p.name.startswith(".")} == {ICS_FILE}:
                shutil.rmtree(child)
        except OSError as exc:
            log.warning("could not clean up a stale directory: %s", type(exc).__name__)


def _redact(text: str, token: str) -> str:
    """Hide the ICS token (and anything shaped like one) in text that is logged or published."""
    return TOKEN_RE.sub("<ICS_TOKEN>", text.replace(token, "<ICS_TOKEN>"))


def _write_outputs(settings: Settings, occurrences: list[Occurrence], now: datetime, status: Status) -> None:
    out = settings.output_dir
    feed_dir = out / settings.ics_token
    feed_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(feed_dir / ICS_FILE, build_ics(occurrences, now))
    pages = render_pages(occurrences, settings.display, now, RenderStatus(last_refresh=now), settings.footer)
    for relative, body in pages.items():
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, body)
    atomic_write(out / STATUS_FILE, status.to_json())
    _remove_stale_feeds(out, settings.ics_token)


def refresh_once(
    settings: Settings,
    fetcher: Fetcher,
    store: DetailStore,
    now: datetime,
    *,
    offline: bool = False,
    stop: threading.Event | None = None,
    started_at: datetime | None = None,
) -> Status:
    """Fetch, filter and write all outputs; on failure keep the old outputs and record the error.

    `offline` marks a rebuild from the raw cache (the fetcher must not reach the network): the
    resulting cache fallbacks are then not reported as errors. `started_at` is the process start,
    the staleness reference while there is no `last_success`; it defaults to `now`.
    """
    started_at = now if started_at is None else started_at
    previous = read_status(settings.output_dir)

    def stale_for(last_success: str | None) -> bool:
        return is_stale(last_success, now=now, started_at=started_at, max_age=stale_after(settings))

    sources: dict[str, dict[str, Any]] = {}
    try:
        store.start_refresh()
        stats = ParseStats()
        pages = {}
        for url in (FIVEWK_URL, WEEKLY_URL):
            result = fetcher.get(url)
            pages[url] = result.text
            sources[url] = {
                "from_cache": result.from_cache,
                "error": None if offline else result.error,
            }
        listed = parse_fivewk(pages[FIVEWK_URL], now, stats)
        entries = parse_weekly_entries(pages[WEEKLY_URL], now, stats)
        weekly = join_weekly(listed, entries)
        kept = cheap_filter(listed, settings.filters, now)
        contests, counts = _resolve_details(kept, weekly, settings, store, stop)
        contests, extra_loaded, warnings = _merge_extras(contests, settings, now)
        occurrences = sorted(
            (Occurrence(c, w) for c in contests for w in c.windows),
            key=lambda o: (o.window.start, o.contest.id),
        )
        errors = [f"{url}: {info['error']}" for url, info in sources.items() if info["error"]]
        kept_success = bool(errors) or offline
        last_success = previous.last_success if kept_success else _iso(now)
        status = Status(
            last_refresh=_iso(now),
            last_success=last_success,
            stale=stale_for(last_success) if kept_success else False,
            counts={
                "listed": len(listed),
                "after_cheap_filters": len(kept),
                **counts,
                "included": len(contests),
                "needs_review": sum(c.needs_review for c in contests),
                "parse_warnings": stats.warnings,
                "extra_loaded": extra_loaded,
                "extra_included": sum(c.is_extra for c in contests),
            },
            sources=sources,
            last_error="; ".join(errors) or None,
            warnings=warnings,
        )
        _write_outputs(settings, occurrences, now, status)
        return status
    except RefreshInterrupted:
        return previous
    except Exception as exc:  # the loop must survive any single failed refresh
        # The message and traceback can hold paths that contain the private ICS token.
        trace = "".join(traceback.format_exception(exc))
        log.error("refresh failed\n%s", _redact(trace, settings.ics_token))
        message = str(exc) if isinstance(exc, FetchError) else f"{type(exc).__name__}: {exc}"
        message = _redact(message, settings.ics_token)
        failed = Status(
            last_refresh=_iso(now),
            last_success=previous.last_success,
            stale=stale_for(previous.last_success),
            counts=previous.counts,
            sources=sources or previous.sources,
            last_error=message,
            warnings=previous.warnings,
        )
        try:
            atomic_write(settings.output_dir / STATUS_FILE, failed.to_json())
        except OSError:
            log.exception("could not write %s", STATUS_FILE)
        return failed


# --- startup and run --------------------------------------------------------------------------


def cache_age(fetcher: Fetcher, now: datetime) -> timedelta | None:
    """Age of the cached 5-week page, or `None` if there is no usable copy."""
    body_path, meta_path = fetcher._cache_paths(FIVEWK_URL)
    try:
        fetched_at = datetime.fromisoformat(json.loads(meta_path.read_text(encoding="utf-8"))["fetched_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not body_path.exists():
        return None
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=UTC)
    return now - fetched_at


class _OfflineTransport(httpx.BaseTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline rebuild", request=request)


def _rebuild_from_cache(settings: Settings, now_fn: Callable[[], datetime], started_at: datetime) -> Status:
    """Rebuild all outputs from the raw caches without any network access."""
    client = httpx.Client(transport=_OfflineTransport())
    try:
        fetcher = Fetcher(client, settings.cache_dir, user_agent=settings.user_agent)
        limiter = RateLimiter(0.0, clock=time.monotonic, sleep=time.sleep)
        store = DetailStore(
            fetcher,
            settings.cache_dir,
            lambda: now_fn().timestamp(),
            limiter,
            max_requests=0,
        )
        return refresh_once(settings, fetcher, store, now_fn(), offline=True, started_at=started_at)
    finally:
        client.close()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def run(
    settings: Settings,
    *,
    client: httpx.Client | None = None,
    stop: threading.Event | None = None,
    now_fn: Callable[[], datetime] = _utcnow,
    install_signal_handlers: bool = True,
) -> None:
    """Serve `OUTPUT_DIR` in a daemon thread and refresh in this thread until `stop` is set."""
    stop = stop if stop is not None else threading.Event()
    started_at = now_fn()
    if install_signal_handlers:
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, lambda *_: stop.set())

    write_placeholder_status(settings.output_dir)
    server = make_server(
        settings.output_dir, settings.port, stale_after=stale_after(settings), started_at=started_at, clock=now_fn
    )
    server_thread = threading.Thread(target=server.serve_forever, name="http", daemon=True)
    server_thread.start()

    owns_client = client is None
    client = client if client is not None else httpx.Client()
    try:
        fetcher = Fetcher(client, settings.cache_dir, user_agent=settings.user_agent)

        def interruptible_sleep(seconds: float) -> None:
            if stop.wait(seconds):
                raise RefreshInterrupted  # never send the next request before the interval is up

        store = DetailStore(
            fetcher,
            settings.cache_dir,
            lambda: now_fn().timestamp(),
            RateLimiter(clock=time.monotonic, sleep=interruptible_sleep),
        )
        interval = timedelta(hours=settings.refresh_hours)
        delay = 0.0
        age = cache_age(fetcher, now_fn())
        if age is not None and age < interval:
            log.info("cached 5-week page is %s old; rebuilding without network access", age)
            _rebuild_from_cache(settings, now_fn, started_at)
            delay = (interval - age).total_seconds()
        while not stop.wait(delay):
            refresh_once(settings, fetcher, store, now_fn(), stop=stop, started_at=started_at)
            delay = interval.total_seconds()
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        if owns_client:
            client.close()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = load_settings_from_env()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    run(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())

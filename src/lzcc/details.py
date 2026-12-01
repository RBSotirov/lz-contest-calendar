"""Contest detail pages: 7-day cache per ID, rate limit, per-refresh request cap."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import timedelta
from enum import Enum
from pathlib import Path

from lzcc.fetch import Fetcher, FetchError, atomic_write
from lzcc.parse import Details, parse_details

DETAILS_URL = "https://www.contestcalendar.com/contestdetails.php?ref={id}"
DEFAULT_TTL = timedelta(days=7)

_ID_RE = re.compile(r"[0-9]{1,9}")


class Source(str, Enum):
    CACHE = "cache"
    FETCHED = "fetched"
    STALE = "stale"
    NONE = "none"


class RateLimiter:
    """Keeps at least `min_interval` seconds between requests, sleeping only the remainder."""

    def __init__(
        self,
        min_interval: float = 2.0,
        *,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
    ) -> None:
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            remainder = self._min_interval - (self._clock() - self._last)
            if remainder > 0:
                self._sleep(remainder)
        self._last = self._clock()


class DetailStore:
    """Detail-page cache at `<cache_dir>/details/<ID>.json`.

    Entry format: JSON object `{"fetched_at": <epoch seconds, float, from the injected clock>,
    "html": <raw page text>}`. An entry is fresh while `now - fetched_at < ttl`.
    """

    def __init__(
        self,
        fetcher: Fetcher,
        cache_dir: Path,
        clock: Callable[[], float],
        limiter: RateLimiter,
        max_requests: int = 100,
        ttl: timedelta = DEFAULT_TTL,
    ) -> None:
        self._fetcher = fetcher
        self._dir = cache_dir / "details"
        self._clock = clock
        self._limiter = limiter
        self._max_requests = max_requests
        self._ttl = ttl.total_seconds()
        self._requests = 0

    @property
    def requests_this_refresh(self) -> int:
        return self._requests

    def start_refresh(self) -> None:
        self._requests = 0

    def get(self, contest_id: str) -> tuple[Details | None, Source]:
        if not _ID_RE.fullmatch(contest_id):
            raise ValueError(f"invalid contest id: {contest_id!r}")
        path = self._dir / f"{contest_id}.json"
        entry = self._read(path)

        if entry is not None and self._clock() - entry[0] < self._ttl:
            return parse_details(entry[1]), Source.CACHE

        if self._requests < self._max_requests:
            html = self._fetch(contest_id)
            if html is not None:
                self._write(path, html)
                return parse_details(html), Source.FETCHED

        if entry is not None:
            return parse_details(entry[1]), Source.STALE
        return None, Source.NONE

    def _fetch(self, contest_id: str) -> str | None:
        self._limiter.wait()
        self._requests += 1
        try:
            result = self._fetcher.get(DETAILS_URL.format(id=contest_id))
        except FetchError:
            return None
        # A set error means Fetcher fell back to its raw copy; that is not a refresh.
        return None if result.error else result.text

    def _write(self, path: Path, html: str) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload = {"fetched_at": self._clock(), "html": html}
        atomic_write(path, json.dumps(payload).encode("utf-8"))

    @staticmethod
    def _read(path: Path) -> tuple[float, str] | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            fetched_at, html = data["fetched_at"], data["html"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if isinstance(fetched_at, bool) or not isinstance(fetched_at, (int, float)):
            return None
        if not isinstance(html, str):
            return None
        return float(fetched_at), html

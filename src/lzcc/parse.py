"""Parsers for the WA7BNM contest calendar pages (5-week list, 8-day page, detail pages).

All datetimes are timezone-aware UTC. The source has no year, so it is inferred: the year that puts
the start closest to ``now`` wins (within +-6 months).

Warnings API: every parser takes an optional ``stats: ParseStats``. Anything skipped (an unparseable
time part, an ID that is not ``[0-9]+``, a contest left without windows) is logged through
``logging`` and counted in ``stats.warnings``; main reads that count into ``status.json``'s
``parse_warnings``. Without ``stats`` the warnings are only logged.

Markup finding that differs from SPEC: the 8-day page carries no contest ID. Its ``#<id>`` anchors
are per-occurrence instance IDs, so ``parse_weekly`` is keyed by that anchor and ``join_weekly``
matches the 8-day entries to the 5-week contests by normalised name + window start.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup, Tag

log = logging.getLogger(__name__)

_ID_RE = re.compile(r"[0-9]{1,9}")
_MONTHS = {
    m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)
}

# Empty cells and the source's "nothing here" placeholder carry no data.
_EMPTY_VALUES = {"", "(none)"}


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError(f"window end {self.end} is not after start {self.start}")


@dataclass(frozen=True)
class Listed:
    id: str
    name: str
    windows: tuple[Window, ...]


@dataclass(frozen=True)
class Details:
    modes_raw: str | None = None
    bands_raw: str | None = None
    rules_url: str | None = None
    exchange: str | None = None
    sponsor: str | None = None


@dataclass(frozen=True)
class Contest:
    id: str
    name: str
    windows: tuple[Window, ...]
    details: Details | None = None
    modes: frozenset[str] = frozenset()
    bands: frozenset[str] = frozenset()
    tags: tuple[str, ...] = ()
    needs_review: bool = False
    # Only curated extra contests (``extra.py``) fill the fields below; ``notes`` can also be merged
    # into a WA7BNM contest that an extra entry duplicates.
    organizer: str | None = None
    notes: str | None = None
    log_deadline_hours: int | None = None
    source_url: str | None = None
    is_extra: bool = False


@dataclass(frozen=True)
class Occurrence:
    contest: Contest
    window: Window


@dataclass(frozen=True)
class WeeklyEntry:
    """One contest instance of the 8-day page; ``anchor`` is its instance ID, not the contest ID."""

    anchor: str
    name: str
    windows: tuple[Window, ...]
    details: Details


@dataclass
class ParseStats:
    warnings: int = 0
    messages: list[str] = field(default_factory=list)

    def warn(self, message: str) -> None:
        log.warning("parse: %s", message)
        self.warnings += 1
        self.messages.append(message)


def safe_url(u: str | None) -> str | None:
    """Keep only absolute http/https URLs; scraped data is untrusted."""
    if not u:
        return None
    u = u.strip()
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in u):
        return None
    try:
        parts = urlparse(u)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return u


def https_url(u: str | None) -> str | None:
    """Like ``safe_url`` but ``https`` only: for links that come from our own config and data files."""
    cleaned = safe_url(u)
    return cleaned if cleaned and urlparse(cleaned).scheme.lower() == "https" else None


# --- time windows -----------------------------------------------------------------------------

_TIME = r"(\d{2})(\d{2})Z"
_DAY = r"([A-Za-z]{3})[A-Za-z]*\s+(\d{1,2})"
# Trailing "(CW)" style suffix is tolerated and ignored.
_SUFFIX = r"\s*(?:\([^)]*\))?\s*"
# "0000Z-0100Z, Monday ( Nov 30)", "0000Z-0300Z, Dec 3", "1800Z-1900Z, Dec 3 (CW)"
_SAME_DAY_RE = re.compile(rf"{_TIME}\s*-\s*{_TIME},\s*(?:[A-Za-z]+\s*\(\s*)?{_DAY}\s*\)?{_SUFFIX}")
# "2200Z, Dec 4 to 1600Z, Dec 6"
_RANGE_RE = re.compile(rf"{_TIME},\s*{_DAY}\s+to\s+{_TIME},\s*{_DAY}{_SUFFIX}")
_LINE_SPLIT_RE = re.compile(r"<br\s*/?>|[\r\n]+", re.IGNORECASE)
_AND_RE = re.compile(r"\s+and(?:\s+|$)|^and\s+", re.IGNORECASE)


def _clock(hh: str, mm: str) -> timedelta:
    h, m = int(hh), int(mm)
    if h > 24 or m > 59 or (h == 24 and m != 0):
        raise ValueError(f"bad time {hh}{mm}Z")
    return timedelta(hours=h, minutes=m)


def _month(name: str) -> int:
    try:
        return _MONTHS[name.lower()]
    except KeyError:
        raise ValueError(f"bad month {name!r}") from None


def _on(year: int, month: int, day: int, clock: timedelta) -> datetime:
    return datetime(year, month, day, tzinfo=UTC) + clock


def _infer_start(month: int, day: int, clock: timedelta, now: datetime) -> datetime:
    best: datetime | None = None
    for year in (now.year - 1, now.year, now.year + 1):
        try:
            cand = _on(year, month, day, clock)
        except ValueError:  # e.g. Feb 29 in a non-leap year
            continue
        if best is None or abs(cand - now) < abs(best - now):
            best = cand
    if best is None:
        raise ValueError(f"bad date {month}/{day}")
    return best


def _parse_part(part: str, now: datetime) -> Window:
    m = _SAME_DAY_RE.fullmatch(part)
    if m:
        h1, m1, h2, m2, mon, day = m.groups()
        start_clock, end_clock = _clock(h1, m1), _clock(h2, m2)
        start = _infer_start(_month(mon), int(day), start_clock, now)
        end = start.replace(hour=0, minute=0) + end_clock
        if end <= start:
            end += timedelta(days=1)
        return Window(start, end)
    m = _RANGE_RE.fullmatch(part)
    if m:
        h1, m1, mon1, day1, h2, m2, mon2, day2 = m.groups()
        start = _infer_start(_month(mon1), int(day1), _clock(h1, m1), now)
        end_clock = _clock(h2, m2)
        end = _on(start.year, _month(mon2), int(day2), end_clock)
        if end < start:
            end = _on(start.year + 1, _month(mon2), int(day2), end_clock)
        return Window(start, end)
    raise ValueError("unrecognised time format")


def parse_windows(text: str, now: datetime, stats: ParseStats | None = None) -> list[Window]:
    """Parse a time cell holding one or more windows; unparseable parts are warned about and skipped."""
    stats = stats if stats is not None else ParseStats()
    windows: list[Window] = []
    parts = [p for line in _LINE_SPLIT_RE.split(text.replace("&nbsp;", " ")) for p in _AND_RE.split(line)]
    for raw in parts:
        part = " ".join(raw.split())  # also folds \xa0
        if not part:
            continue
        try:
            windows.append(_parse_part(part, now))
        except ValueError as exc:
            stats.warn(f"cannot parse time {part!r}: {exc}")
    return windows


# --- 5-week list ------------------------------------------------------------------------------


def _ref_of(href: str) -> str | None:
    """The ``ref`` query value of a contestdetails link, ``None`` if the link has no ref at all.

    A link ``urlparse`` cannot handle yields ``""``, which the caller rejects as an invalid ID.
    """
    try:
        values = parse_qs(urlparse(href).query, keep_blank_values=True).get("ref")
    except ValueError:
        return ""
    return values[0] if values else None


def _text_with_breaks(cell: Tag) -> str:
    for br in cell.find_all("br"):
        br.replace_with("\n")
    return cell.get_text()


def parse_fivewk(html: str, now: datetime, stats: ParseStats | None = None) -> list[Listed]:
    """One ``Listed`` per contest ID (rows repeating an ID are merged), windows sorted by start."""
    stats = stats if stats is not None else ParseStats()
    soup = BeautifulSoup(html, "html.parser")
    names: dict[str, str] = {}
    windows: dict[str, list[Window]] = {}
    for link in soup.find_all("a", href=re.compile(r"contestdetails\.php")):
        ref = _ref_of(link["href"])
        if ref is None:  # the legend's "+" link, not a contest row
            continue
        if not _ID_RE.fullmatch(ref):
            stats.warn(f"skipping contest with invalid ID {ref!r}")
            continue
        marker = link.find_parent("span") or link
        cell = marker.find_parent("td")
        if cell is None:
            stats.warn(f"contest {ref}: link outside a table cell")
            continue
        name = " ".join(
            "".join(c.get_text() if isinstance(c, Tag) else str(c) for c in cell.children if c is not marker).split()
        )
        time_cell = cell.find_next_sibling("td")
        found = parse_windows(_text_with_breaks(time_cell), now, stats) if time_cell else []
        if not found:
            stats.warn(f"contest {ref} ({name!r}): no usable time window, dropped")
            continue
        names.setdefault(ref, name)
        known = windows.setdefault(ref, [])
        known.extend(w for w in found if w not in known)
    return [Listed(i, names[i], tuple(sorted(w, key=lambda x: x.start))) for i, w in windows.items()]


# --- detail pages and the 8-day page ----------------------------------------------------------


def _value(cell: Tag) -> str | None:
    lines = [" ".join(s.split()) for s in _text_with_breaks(cell).split("\n")]
    text = " / ".join(s for s in lines if s)
    return None if text in _EMPTY_VALUES else text


def _details_from_rows(rows: list[Tag]) -> Details:
    fields: dict[str, Tag] = {}
    for row in rows:
        label = row.find("td", class_="twhite")
        value = label.find_next_sibling("td") if label else None
        if label is not None and value is not None:
            fields.setdefault(label.get_text().strip().rstrip(":").strip().lower(), value)

    def text(key: str) -> str | None:
        return _value(fields[key]) if key in fields else None

    rules = fields.get("find rules at")
    link = rules.find("a", href=True) if rules else None
    rules_url = safe_url(link["href"] if link else (text("find rules at")))
    return Details(
        modes_raw=text("mode"),
        bands_raw=text("bands"),
        rules_url=rules_url,
        exchange=text("exchange"),
        sponsor=text("sponsor"),
    )


def parse_details(html: str) -> Details:
    soup = BeautifulSoup(html, "html.parser")
    return _details_from_rows(soup.find_all("tr"))


def parse_weekly_entries(html: str, now: datetime, stats: ParseStats | None = None) -> list[WeeklyEntry]:
    stats = stats if stats is not None else ParseStats()
    soup = BeautifulSoup(html, "html.parser")
    entries: list[WeeklyEntry] = []
    for title in soup.find_all("td", class_="bgray"):
        anchor = title.find("a", attrs={"name": True})
        if anchor is None:
            continue
        key = anchor["name"]
        if not _ID_RE.fullmatch(key):
            stats.warn(f"skipping 8-day entry with invalid anchor {key!r}")
            continue
        name = " ".join(anchor.get_text().split())
        strong = title.find("strong")
        first_row = title.find_parent("tr")
        if strong is None or first_row is None:
            stats.warn(f"skipping 8-day entry {key!r}: no time text or table row")
            continue
        time_text = "".join(
            c.get_text() if isinstance(c, Tag) else str(c) for c in strong.children if c is not anchor
        ).lstrip(": ")
        rows: list[Tag] = []
        for row in first_row.find_next_siblings("tr"):
            if row.find("td", class_="bgray"):
                break
            rows.append(row)
        entries.append(WeeklyEntry(key, name, tuple(parse_windows(time_text, now, stats)), _details_from_rows(rows)))
    return entries


def parse_weekly(html: str, now: datetime | None = None, stats: ParseStats | None = None) -> dict[str, Details]:
    """Details of every 8-day entry keyed by its ``#<id>`` anchor (an instance ID, see module doc).

    ``now`` is only needed for the time text, which this mapping drops; it defaults to the current time.
    """
    now = now or datetime.now(UTC)
    return {e.anchor: e.details for e in parse_weekly_entries(html, now, stats)}


def _norm_name(name: str) -> str:
    return " ".join(re.sub(r"\s*\([^)]*\)\s*$", "", name).lower().split())


def join_weekly(listed: list[Listed], entries: list[WeeklyEntry]) -> dict[str, Details]:
    """Map 5-week contest ID -> 8-day details by normalised name and a shared window start."""
    index: dict[tuple[str, datetime], Details] = {}
    for e in entries:
        for w in e.windows:
            index.setdefault((_norm_name(e.name), w.start), e.details)
    joined: dict[str, Details] = {}
    for item in listed:
        for w in item.windows:
            hit = index.get((_norm_name(item.name), w.start))
            if hit is not None:
                joined.setdefault(item.id, hit)
    return joined

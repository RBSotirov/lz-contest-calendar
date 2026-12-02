"""Curated local contests from ``data/extra_contests.yaml`` (contests WA7BNM does not list).

The file is a YAML list; an empty or comment-only file is valid. ``load_extra_contests`` never raises
for content problems: a missing file gives an empty result, an unreadable or invalid file one
warning, and a bad entry one warning naming it while the other entries still load. Every warning is
also logged.

Required keys: ``name``, ``organizer``, ``start``, ``end``, ``source_url``. Optional: ``modes``,
``bands``, ``rules_url``, ``log_deadline``, ``notes``. A missing ``modes`` or ``bands`` marks the
contest ``needs_review``. Unknown keys warn (typo catch) but the entry still loads.

* ``start`` / ``end`` need an explicit UTC offset. PyYAML loads ``15:30+02:00`` (no seconds) as a
  *string* and ``15:30:00+02:00`` as an aware *datetime*; both are accepted. A date, a naive value
  and anything that is not ISO 8601 is rejected.
* ``log_deadline`` is ``<n>h`` or ``<n>d`` after the contest end, stored as hours.
* Safety checks against the refresh ``now``: an entry that has ended is skipped silently (counted in
  ``ExtraResult.ended``); one starting more than 400 days ahead is rejected as a likely wrong year.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import yaml

from lzcc.filters import KNOWN_BANDS, KNOWN_MODES, canon_mode
from lzcc.parse import Contest, Details, Window, https_url

log = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "extra_contests.yaml"
MAX_DAYS_AHEAD = 400
MAX_NOTES_LENGTH = 500

_REQUIRED = ("name", "organizer", "start", "end", "source_url")
_OPTIONAL = ("modes", "bands", "rules_url", "log_deadline", "notes")
_LOG_DEADLINE_RE = re.compile(r"(\d+)\s*([hd])", re.IGNORECASE)


@dataclass(frozen=True)
class ExtraResult:
    contests: list[Contest] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ended: int = 0


def name_key(name: str) -> str:
    """Name for matching an extra entry to a WA7BNM contest: case and punctuation do not matter."""
    return " ".join(re.sub(r"[\W_]+", " ", name.casefold()).split())


def _moment(value: Any, key: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        raise ValueError(f"{key} is a date; give a time with a UTC offset, e.g. 2027-01-30T15:30+02:00")
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{key} {value!r} is not an ISO 8601 timestamp") from None
    else:
        raise ValueError(f"{key} must be an ISO 8601 timestamp with a UTC offset")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{key} has no UTC offset; write e.g. 2027-01-30T15:30+02:00")
    try:
        return parsed.astimezone(UTC)
    except OverflowError:
        raise ValueError(f"{key} is outside the supported years (1-9999 in UTC)") from None


def _text(raw: dict[str, Any], key: str) -> str:
    value = raw[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def _url(raw: dict[str, Any], key: str) -> str:
    cleaned = https_url(_text(raw, key))
    if cleaned is None:
        raise ValueError(f"{key} must be a https:// URL with a host and no spaces")
    return cleaned


def _tokens(value: Any, key: str, known: frozenset[str], canon: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{key} must be a list of strings")
    canonical = {canon(v) for v in value}
    unknown = sorted(canonical - known)
    if unknown:
        raise ValueError(f"unknown {key}: {', '.join(unknown)}")
    return frozenset(canonical)


def _log_deadline_hours(value: Any) -> int | None:
    if value is None:
        return None
    match = _LOG_DEADLINE_RE.fullmatch(value.strip()) if isinstance(value, str) else None
    if match is None or int(match.group(1)) == 0:
        raise ValueError(f"log_deadline {value!r} must look like '48h' or '7d'")
    return int(match.group(1)) * (24 if match.group(2).lower() == "d" else 1)


def _contest(raw: dict[str, Any], now: datetime) -> Contest | None:
    """The contest of one entry, ``None`` if it has ended; ``ValueError`` names what is wrong."""
    missing = [key for key in _REQUIRED if raw.get(key) is None]
    if missing:
        raise ValueError(f"missing required key {', '.join(missing)}")
    name = _text(raw, "name")
    start, end = _moment(raw["start"], "start"), _moment(raw["end"], "end")
    if end <= start:
        raise ValueError("end must be after start")
    source_url = _url(raw, "source_url")
    rules_url = _url(raw, "rules_url") if raw.get("rules_url") is not None else None
    modes = _tokens(raw.get("modes"), "modes", KNOWN_MODES, canon_mode)
    bands = _tokens(raw.get("bands"), "bands", KNOWN_BANDS, lambda b: b.strip().lower())
    log_deadline = _log_deadline_hours(raw.get("log_deadline"))
    notes = None
    if raw.get("notes") is not None:
        notes = _text(raw, "notes")
        if len(notes) > MAX_NOTES_LENGTH:
            raise ValueError(f"notes are longer than {MAX_NOTES_LENGTH} characters")
    if end <= now:
        return None
    if start > now + timedelta(days=MAX_DAYS_AHEAD):
        raise ValueError(f"start {start:%Y-%m-%d} is more than {MAX_DAYS_AHEAD} days ahead; wrong year?")
    digest = sha256(f"{name_key(name)}|{start:%Y%m%dT%H%M%SZ}".encode()).hexdigest()[:12]
    return Contest(
        id=f"extra-{digest}",
        name=name,
        windows=(Window(start, end),),
        details=Details(rules_url=rules_url),
        modes=modes,
        bands=bands,
        needs_review=not modes or not bands,
        organizer=_text(raw, "organizer"),
        notes=notes,
        log_deadline_hours=log_deadline,
        source_url=source_url,
        is_extra=True,
    )


def load_extra_contests(path: Path, now: datetime) -> ExtraResult:
    """All valid, not yet ended entries of ``path`` (before any window or name filtering)."""
    warnings: list[str] = []

    def warn(message: str) -> None:
        log.warning("extra contests: %s", message)
        warnings.append(message)

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ExtraResult()
    except (OSError, ValueError, yaml.YAMLError) as exc:  # UnicodeDecodeError is a ValueError
        warn(f"cannot read {path.name}: {type(exc).__name__}")
        return ExtraResult(warnings=warnings)
    if data is None:
        return ExtraResult()
    if not isinstance(data, list):
        warn(f"{path.name} must be a list of entries")
        return ExtraResult(warnings=warnings)

    contests: list[Contest] = []
    seen: set[str] = set()
    ended = 0
    for index, raw in enumerate(data, 1):
        label = raw["name"] if isinstance(raw, dict) and isinstance(raw.get("name"), str) else f"entry {index}"
        if not isinstance(raw, dict):
            warn(f"{label}: must be a mapping")
            continue
        try:
            contest = _contest(raw, now)
        except ValueError as exc:
            warn(f"{label}: {exc}")
            continue
        if contest is None:
            ended += 1
            continue
        if contest.id in seen:
            warn(f"{label}: duplicate of an earlier entry")
            continue
        seen.add(contest.id)
        unknown = sorted(str(k) for k in raw if k not in _REQUIRED + _OPTIONAL)
        if unknown:
            warn(f"{label}: unknown key {', '.join(unknown)} (ignored)")
        contests.append(contest)
    return ExtraResult(contests, warnings, ended)

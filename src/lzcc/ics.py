"""Private ICS feed: one VEVENT per contest occurrence.

The feed knows nothing about the access token; main serves it from the token path.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from hashlib import sha256

from icalendar import Calendar, Event

from lzcc.parse import Occurrence, safe_url

PRODID = "-//lz-contest-calendar//EN"
CALENDAR_NAME = "LZ Contest Calendar"
DETAILS_URL = "https://www.contestcalendar.com/contestdetails.php?ref={id}"
_UID_DOMAIN = "lz-contest-calendar"


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(UTC)


def _uid(contest_id: str, start: datetime) -> str:
    digest = sha256(f"{contest_id}|{_utc(start):%Y%m%dT%H%M%SZ}".encode()).hexdigest()[:32]
    return f"{digest}@{_UID_DOMAIN}"


def _event(occ: Occurrence, now: datetime) -> Event:
    contest, window = occ.contest, occ.window
    rules_url = safe_url(contest.details.rules_url) if contest.details else None
    summary = contest.name
    if contest.modes:
        summary += f" ({', '.join(sorted(contest.modes))})"
    lines: list[str] = []
    if contest.modes:
        lines.append(f"Modes: {', '.join(sorted(contest.modes))}")
    if contest.bands:
        lines.append(f"Bands: {', '.join(sorted(contest.bands))}")
    if contest.organizer:
        lines.append(f"Organizer: {contest.organizer}")
    if rules_url:
        lines.append(f"Rules: {rules_url}")
    if contest.log_deadline_hours is not None:
        lines.append(f"Log deadline: {contest.log_deadline_hours} h after the end")
    if contest.is_extra:
        lines.append(f"Source: {contest.source_url}")
    else:
        lines.append(f"WA7BNM: {DETAILS_URL.format(id=contest.id)}")
    if contest.notes:
        lines.append(f"Notes: {contest.notes}")

    event = Event()
    event.add("uid", _uid(contest.id, window.start))
    event.add("dtstamp", _utc(now))
    event.add("dtstart", _utc(window.start))
    event.add("dtend", _utc(window.end))
    event.add("summary", summary)
    event.add("description", "\n".join(lines))
    url = rules_url or (contest.source_url if contest.is_extra else None)
    if url:
        event.add("url", url)
    return event


def build_ics(occurrences: Iterable[Occurrence], now: datetime) -> bytes:
    """RFC 5545 calendar, events sorted by (start, id) so the output ignores input order."""
    ordered = sorted(occurrences, key=lambda o: (_utc(o.window.start), o.contest.id))
    cal = Calendar()
    cal.add("version", "2.0")
    cal.add("prodid", PRODID)
    cal.add("x-wr-calname", CALENDAR_NAME)
    for occ in ordered:
        cal.add_component(_event(occ, now))
    return cal.to_ical()

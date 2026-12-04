"""Bilingual static HTML rendering (bg + en) of the filtered contest occurrences.

``render_pages`` returns ``{"index.html": <bg bytes>, "en/index.html": <en bytes>}``. All visitor-facing
text comes from ``i18n/<lang>.yaml`` through ``t(key)`` (a missing key raises ``KeyError``); contest
data is scraped and therefore only ever reaches the page through Jinja2 autoescaping.

Inputs
- ``cfg_display``: mapping with ``timezone`` (IANA name, e.g. ``Europe/Sofia``) and optionally ``title``
  (falls back to ``header.title_default``) and ``intro`` (``{lang: text}``, plain text; ``en`` is the fallback).
- ``status``: a ``RenderStatus`` (or any mapping / object with a ``last_refresh`` attribute or key holding
  an aware ``datetime`` or an ISO-8601 string; ``None`` hides the header's refresh time).

CSP: ``templates/app.js`` and ``templates/app.css`` are inlined byte-for-byte into a bare ``<script>`` and
``<style>`` element; ``inline_hashes()`` returns the base64 SHA-256 of exactly those bytes for the server's
``Content-Security-Policy``. The template carries no inline ``style=`` or ``on*=`` attributes.

Asset directories are located relative to this file (the repository layout), never the working directory.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

from lzcc.parse import Occurrence, safe_url

_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = _ROOT / "templates"
I18N_DIR = _ROOT / "i18n"

LANGS = ("bg", "en")
_PAGE_PATHS = {"bg": "index.html", "en": "en/index.html"}
_LANG_HREFS = {"bg": "/", "en": "/en/"}
_DETAILS_URL = "https://www.contestcalendar.com/contestdetails.php?ref="
_MODE_ORDER = ("CW", "SSB", "FM", "AM", "FT8", "FT4", "DIGITAL", "PSK", "RTTY", "SSTV")
# Colour group of every known mode; the digital modes share one colour.
MODE_GROUPS: dict[str, str] = {
    "CW": "cw",
    "SSB": "ssb",
    "FM": "fm",
    "AM": "am",
    "FT8": "digital",
    "FT4": "digital",
    "DIGITAL": "digital",
    "PSK": "digital",
    "RTTY": "rtty",
    "SSTV": "sstv",
}
# Legend rows: (colour group, i18n key of its label).
LEGEND = (
    ("cw", "legend.cw"),
    ("ssb", "legend.ssb"),
    ("am", "legend.am"),
    ("fm", "legend.fm"),
    ("digital", "legend.digital"),
    ("rtty", "legend.rtty"),
    ("sstv", "legend.sstv"),
)
# Zone names whose clock is UTC: a card shows its time once, followed by "UTC". Keep in step with UTC_ZONES in app.js.
UTC_ZONES = frozenset(
    {"UTC", "Etc/UTC", "Etc/UCT", "UCT", "Etc/Universal", "Universal", "Etc/Zulu", "Zulu", "Etc/GMT", "GMT"}
)
_BAND_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(cm|m)", re.IGNORECASE)
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True)
class RenderStatus:
    last_refresh: datetime | None = None


@dataclass(frozen=True)
class FooterLink:
    """A configured footer link; ``labels`` maps a language code to its text and always has ``en``."""

    url: str
    labels: Mapping[str, str]


@dataclass(frozen=True)
class Footer:
    """Optional footer links from the config: ``qrz`` is ``(url, callsign)``."""

    qrz: tuple[str, str] | None = None
    links: tuple[FooterLink, ...] = ()


# --- assets and hashes ----------------------------------------------------------------------


def _asset_bytes(name: str) -> bytes:
    return (TEMPLATES_DIR / name).read_bytes()


def _sha256_b64(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


def inline_hashes() -> tuple[str, str]:
    """``(script_sha256_b64, style_sha256_b64)`` of the exact bytes of ``app.js`` / ``app.css``."""
    return _sha256_b64(_asset_bytes("app.js")), _sha256_b64(_asset_bytes("app.css"))


# --- i18n -----------------------------------------------------------------------------------


@cache
def _load_i18n(lang: str) -> dict[str, Any]:
    return yaml.safe_load((I18N_DIR / f"{lang}.yaml").read_text(encoding="utf-8"))


def _translator(strings: Mapping[str, Any]) -> Any:
    def t(key: str) -> Any:
        node: Any = strings
        for part in key.split("."):
            if not isinstance(node, Mapping) or part not in node:
                raise KeyError(f"missing i18n key {key!r}")
            node = node[part]
        return node

    return t


def _json_for_script(data: Any) -> str:
    """JSON safe inside a ``<script>`` element: no ``<``, ``>`` or ``&`` survives unescaped."""
    return json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


# --- links ----------------------------------------------------------------------------------


def _utc_stamp(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def details_url(contest_id: str) -> str:
    return _DETAILS_URL + quote(contest_id, safe="")


def gcal_link(occ: Occurrence) -> str:
    contest, window = occ.contest, occ.window
    lines = [contest.source_url if contest.is_extra and contest.source_url else details_url(contest.id)]
    rules = safe_url(contest.details.rules_url) if contest.details else None
    if rules:
        lines.append(rules)
    params = {
        "action": "TEMPLATE",
        "text": contest.name,
        "dates": f"{_utc_stamp(window.start)}/{_utc_stamp(window.end)}",
        "details": "\n".join(lines),
    }
    return "https://calendar.google.com/calendar/render?" + urlencode(params, quote_via=quote)


# --- view model -----------------------------------------------------------------------------


def _band_key(band: str) -> tuple[int, float, str]:
    m = _BAND_RE.fullmatch(band.strip())
    if not m:
        return (1, 0.0, band)
    metres = float(m.group(1)) / (100 if m.group(2).lower() == "cm" else 1)
    return (0, -metres, band)  # longest wavelength first


def _mode_key(mode: str) -> tuple[int, str]:
    return (_MODE_ORDER.index(mode), mode) if mode in _MODE_ORDER else (len(_MODE_ORDER), mode)


def _fmt_clock(dt: datetime) -> str:
    return f"{dt.hour:02d}:{dt.minute:02d}"


def _fmt_date(dt: datetime, months: Sequence[str]) -> str:
    return f"{dt.day} {months[dt.month - 1]}"


def _fmt_range(start: datetime, end: datetime, months: Sequence[str], *, full: bool) -> str:
    """``HH:MM–HH:MM`` for a same-day window, otherwise with dates; ``full`` always adds the dates."""
    if not full and start.date() == end.date():
        return f"{_fmt_clock(start)}–{_fmt_clock(end)}"
    return f"{_fmt_date(start, months)} {_fmt_clock(start)} – {_fmt_date(end, months)} {_fmt_clock(end)}"


def _fmt_duration(delta: timedelta, t: Any) -> str:
    minutes = int(delta.total_seconds() // 60)
    hours, mins = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} {t('badge.h')}")
    if mins or not hours:
        parts.append(f"{mins} {t('badge.min')}")
    return " ".join(parts)


def _fmt_log_deadline(hours: int | None, t: Any) -> str | None:
    if hours is None:
        return None
    n, unit = (hours // 24, t("badge.d")) if hours >= 72 and hours % 24 == 0 else (hours, t("badge.h"))
    return t("log_deadline_value").format(n=n, unit=unit)


def _badge(start: datetime, end: datetime, now: datetime, t: Any) -> tuple[str, str]:
    if start <= now < end:
        return "live", t("badge.live_now")
    minutes = max(1, round((start - now).total_seconds() / 60))
    if minutes >= 48 * 60:
        n, unit = minutes // 1440, t("badge.d")
    elif minutes >= 60:
        n, unit = minutes // 60, t("badge.h")
    else:
        n, unit = minutes, t("badge.min")
    return "soon", t("badge.starts_in").format(n=n, unit=unit)


def _slot(occ: Occurrence, tz: ZoneInfo, t: Any) -> dict[str, Any]:
    months = t("months")
    start = occ.window.start.astimezone(UTC)
    end = occ.window.end.astimezone(UTC)
    local_start, local_end = start.astimezone(tz), end.astimezone(tz)
    return {
        "start": int(start.timestamp()),
        "end": int(end.timestamp()),
        "local_clock": _fmt_clock(local_start),
        "utc_clock": _fmt_clock(start),
        "local_short": _fmt_range(local_start, local_end, months, full=False),
        "utc_short": _fmt_range(start, end, months, full=False),
        "local_full": _fmt_range(local_start, local_end, months, full=True),
        "utc_full": _fmt_range(start, end, months, full=True),
        "gcal_url": gcal_link(occ),
    }


def _group_sessions(live: Sequence[Occurrence], tz: ZoneInfo, now: datetime) -> list[list[Occurrence]]:
    """Sessions of one contest on one display-tz day (``max(start, now)``) as one group, in card order."""
    groups: dict[tuple[str, Any], list[Occurrence]] = {}
    for occ in sorted(live, key=lambda o: o.window.start):
        day = max(occ.window.start, now).astimezone(tz).date()
        groups.setdefault((occ.contest.id, day), []).append(occ)
    return sorted(
        groups.values(),
        key=lambda g: (max(g[0].window.start, now), g[0].window.start, g[0].contest.name, g[0].contest.id),
    )


def _badge_for_slots(slots: Sequence[Mapping[str, Any]], now: datetime, t: Any) -> tuple[str, str]:
    """Live while any slot runs, otherwise the countdown to the earliest slot still to start."""
    stamp = now.timestamp()
    for slot in slots:
        if slot["start"] <= stamp < slot["end"]:
            return _badge(now, now + timedelta(seconds=1), now, t)
    upcoming = next((s for s in slots if s["start"] > stamp), slots[0])
    return _badge(datetime.fromtimestamp(upcoming["start"], UTC), datetime.fromtimestamp(upcoming["end"], UTC), now, t)


def _card(group: Sequence[Occurrence], tz: ZoneInfo, now: datetime, t: Any) -> dict[str, Any]:
    contest = group[0].contest
    slots = [_slot(occ, tz, t) for occ in group]
    state, badge_text = _badge_for_slots(slots, now, t)
    durations = {s["end"] - s["start"] for s in slots}
    if len(slots) > 1:
        times_local = ", ".join(s["local_clock"] for s in slots)
        times_utc = ", ".join(s["utc_clock"] for s in slots)
    else:
        times_local, times_utc = slots[0]["local_short"], slots[0]["utc_short"]
    details = contest.details
    return {
        "name": contest.name,
        "contest_id": contest.id,
        "start": slots[0]["start"],
        "end": slots[-1]["end"],
        "modes": sorted(contest.modes, key=_mode_key),
        "bands": sorted(contest.bands, key=_band_key),
        "tags": list(contest.tags),
        "needs_review": contest.needs_review,
        "badge_state": state,
        "badge_text": badge_text,
        "slots": slots,
        "times_local": times_local,
        "times_utc": times_utc,
        "duration": _fmt_duration(timedelta(seconds=durations.pop()), t) if len(durations) == 1 else None,
        "rules_url": safe_url(details.rules_url) if details else None,
        "details_url": None if contest.is_extra else details_url(contest.id),
        "source_url": contest.source_url if contest.is_extra else None,
        "organizer": contest.organizer,
        "log_deadline": _fmt_log_deadline(contest.log_deadline_hours, t),
        "notes": contest.notes,
        "exchange": details.exchange if details else None,
        "sponsor": details.sponsor if details else None,
    }


def _day_title(day: Any, today: Any, t: Any) -> str:
    if day == today:
        return t("today")
    if day == today + timedelta(days=1):
        return t("tomorrow")
    return t("js.day_label").format(weekday=t("weekdays")[day.weekday()], day=day.day, month=t("months")[day.month - 1])


def _last_refresh(status: Any, tz: ZoneInfo, t: Any) -> dict[str, str] | None:
    value = status.get("last_refresh") if isinstance(status, Mapping) else getattr(status, "last_refresh", None)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    local = value.astimezone(tz)
    return {
        "iso": value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "text": f"{_fmt_date(local, t('months'))} {_fmt_clock(local)}",
    }


def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
        undefined=StrictUndefined,
    )


def _intro_view(text: str) -> dict[str, str | None]:
    """The intro as ``full`` plus its first sentence and the ``rest`` (``None`` without a sentence break)."""
    parts = _SENTENCE_BREAK_RE.split(text, maxsplit=1)
    return {"full": text, "first": parts[0], "rest": parts[1] if len(parts) > 1 else None}


def _intro_for(cfg_display: Mapping[str, Any], lang: str) -> dict[str, str | None] | None:
    """The configured intro for ``lang`` (English when that language has none), or ``None`` without one."""
    raw = cfg_display.get("intro")
    if not isinstance(raw, Mapping):
        return None
    text = raw.get(lang) or raw.get("en")
    return _intro_view(str(text)) if text else None


def _header_links(footer: Footer, lang: str, t: Any) -> list[dict[str, str]]:
    """The header links in display order: WA7BNM, QRZ, then ``display.links``."""
    links: list[dict[str, str]] = [{"url": t("footer.attribution_url"), "label": t("header.wa7bnm_link")}]
    if footer.qrz:
        url, callsign = footer.qrz
        links.append({"url": url, "label": t("header.qrz").format(callsign=callsign)})
    for link in footer.links:
        links.append({"url": link.url, "label": link.labels.get(lang) or link.labels["en"]})
    return links


def _render_one(
    lang: str,
    occurrences: Sequence[Occurrence],
    cfg_display: Mapping[str, Any],
    tz: ZoneInfo,
    now: datetime,
    status: Any,
    footer: Footer,
) -> bytes:
    strings = _load_i18n(lang)
    t = _translator(strings)
    today = now.astimezone(tz).date()

    live = [o for o in occurrences if o.window.end > now]
    days: list[dict[str, Any]] = []
    for group in _group_sessions(live, tz, now):
        day = max(group[0].window.start, now).astimezone(tz).date()
        if not days or days[-1]["date"] != day.isoformat():
            days.append({"date": day.isoformat(), "title": _day_title(day, today, t), "cards": []})
        days[-1]["cards"].append(_card(group, tz, now, t))

    all_cards = [c for d in days for c in d["cards"]]
    modes = sorted({m for c in all_cards for m in c["modes"]}, key=_mode_key)
    bands = sorted({b for c in all_cards for b in c["bands"]}, key=_band_key)
    used_groups = {MODE_GROUPS[m] for m in modes if m in MODE_GROUPS}

    langs = [
        {
            "code": code,
            "label": _load_i18n(code)["lang_code"].upper(),
            "name": _load_i18n(code)["lang_name"],
            "href": _LANG_HREFS[code],
            "current": code == lang,
        }
        for code in LANGS
    ]
    html = (
        _environment()
        .get_template("page.html.j2")
        .render(
            t=t,
            lang=lang,
            tz_name=tz.key,
            langs=langs,
            title=cfg_display.get("title") or t("header.title_default"),
            intro=_intro_for(cfg_display, lang),
            refresh=_last_refresh(status, tz, t),
            days=days,
            header_links=_header_links(footer, lang, t),
            modes=modes,
            mode_groups=MODE_GROUPS,
            legend=[row for row in LEGEND if row[0] in used_groups],
            utc_only=tz.key in UTC_ZONES,
            bands=bands,
            i18n_json=Markup(_json_for_script(strings["js"])),
            script=Markup(_asset_bytes("app.js").decode("utf-8")),
            style=Markup(_asset_bytes("app.css").decode("utf-8")),
        )
    )
    return html.encode("utf-8")


def render_pages(
    occurrences: Sequence[Occurrence],
    cfg_display: Mapping[str, Any],
    now: datetime,
    status: Any,
    footer: Footer | None = None,
) -> dict[str, bytes]:
    """Render ``index.html`` (bg) and ``en/index.html`` (en); ended occurrences are dropped."""
    tz = ZoneInfo(cfg_display["timezone"])
    footer = footer if footer is not None else Footer()
    return {_PAGE_PATHS[lang]: _render_one(lang, occurrences, cfg_display, tz, now, status, footer) for lang in LANGS}


def render_starting_pages() -> dict[str, bytes]:
    """The first-start pages, keyed like ``render_pages``: both languages on each, the path's language first."""
    template = _environment().get_template("starting.html.j2")
    style = Markup(_asset_bytes("app.css").decode("utf-8"))
    pages: dict[str, bytes] = {}
    for primary in LANGS:
        order = (primary, *(c for c in LANGS if c != primary))
        sections = [{"code": code, **_load_i18n(code)["starting"]} for code in order]
        html = template.render(t=_translator(_load_i18n(primary)), lang=primary, sections=sections, style=style)
        pages[_PAGE_PATHS[primary]] = html.encode("utf-8")
    return pages

"""Bilingual static HTML rendering (bg + en) of the filtered contest occurrences.

``render_pages`` returns ``{"index.html": <bg bytes>, "en/index.html": <en bytes>}``. All visitor-facing
text comes from ``i18n/<lang>.yaml`` through ``t(key)`` (a missing key raises ``KeyError``); contest
data is scraped and therefore only ever reaches the page through Jinja2 autoescaping.

Inputs
- ``cfg_display``: mapping with ``timezone`` (IANA name, e.g. ``Europe/Sofia``) and optionally ``title``
  (falls back to ``header.title_default``).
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
_MODE_ORDER = ("CW", "SSB", "DIGITAL", "RTTY")
_BAND_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(cm|m)", re.IGNORECASE)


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


def _card(occ: Occurrence, tz: ZoneInfo, now: datetime, t: Any) -> dict[str, Any]:
    contest, window = occ.contest, occ.window
    months = t("months")
    start = window.start.astimezone(UTC)
    end = window.end.astimezone(UTC)
    local_start, local_end = start.astimezone(tz), end.astimezone(tz)
    state, badge_text = _badge(start, end, now, t)
    details = contest.details
    return {
        "name": contest.name,
        "start": int(start.timestamp()),
        "end": int(end.timestamp()),
        "modes": sorted(contest.modes, key=_mode_key),
        "bands": sorted(contest.bands, key=_band_key),
        "tags": list(contest.tags),
        "needs_review": contest.needs_review,
        "badge_state": state,
        "badge_text": badge_text,
        "local_short": _fmt_range(local_start, local_end, months, full=False),
        "utc_short": _fmt_range(start, end, months, full=False),
        "local_full": _fmt_range(local_start, local_end, months, full=True),
        "utc_full": _fmt_range(start, end, months, full=True),
        "duration": _fmt_duration(end - start, t),
        "rules_url": safe_url(details.rules_url) if details else None,
        "details_url": None if contest.is_extra else details_url(contest.id),
        "source_url": contest.source_url if contest.is_extra else None,
        "organizer": contest.organizer,
        "log_deadline": _fmt_log_deadline(contest.log_deadline_hours, t),
        "notes": contest.notes,
        "gcal_url": gcal_link(occ),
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


def _footer_view(footer: Footer, lang: str, t: Any) -> list[dict[str, str]]:
    """The configured footer links in display order: QRZ first, then ``display.links``."""
    links: list[dict[str, str]] = []
    if footer.qrz:
        url, callsign = footer.qrz
        links.append({"url": url, "label": t("footer.qrz").format(callsign=callsign)})
    for link in footer.links:
        links.append({"url": link.url, "label": link.labels.get(lang) or link.labels["en"]})
    return links


def _render_one(
    lang: str,
    occurrences: Sequence[Occurrence],
    title: str | None,
    tz: ZoneInfo,
    now: datetime,
    status: Any,
    footer: Footer,
) -> bytes:
    strings = _load_i18n(lang)
    t = _translator(strings)
    today = now.astimezone(tz).date()

    live = [o for o in occurrences if o.window.end > now]
    live.sort(key=lambda o: (max(o.window.start, now), o.window.start, o.contest.name))
    days: list[dict[str, Any]] = []
    for occ in live:
        day = max(occ.window.start, now).astimezone(tz).date()
        if not days or days[-1]["date"] != day.isoformat():
            days.append({"date": day.isoformat(), "title": _day_title(day, today, t), "cards": []})
        days[-1]["cards"].append(_card(occ, tz, now, t))

    all_cards = [c for d in days for c in d["cards"]]
    modes = sorted({m for c in all_cards for m in c["modes"]}, key=_mode_key)
    bands = sorted({b for c in all_cards for b in c["bands"]}, key=_band_key)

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
            langs=langs,
            title=title or t("header.title_default"),
            refresh=_last_refresh(status, tz, t),
            days=days,
            footer=_footer_view(footer, lang, t),
            modes=modes,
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
    title = cfg_display.get("title")
    footer = footer if footer is not None else Footer()
    return {_PAGE_PATHS[lang]: _render_one(lang, occurrences, title, tz, now, status, footer) for lang in LANGS}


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

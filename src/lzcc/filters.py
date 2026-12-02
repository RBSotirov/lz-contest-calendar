"""The two filter stages, mode/band normalisation, ``include.always`` and manual tags.

Decisions documented here (the SPEC leaves them open):

* Name patterns (``exclude.name_patterns``, ``include.always``, ``tags.manual[].match``) are matched
  with ``re.search`` and are **case-sensitive**. An author who wants case-insensitive matching writes
  ``(?i)`` in the pattern.
* ``HF`` expands to the contest bands 160/80/40/20/15/10m (no WARC bands); ``Low Band`` to 160/80/40m;
  ``VHF`` to 6m and 2m; ``UHF`` to 70cm. These are assumptions about the source's wording.
* Stage 2 judges the mode and the band field independently: a field that is missing or has no
  recognised token passes (and sets ``needs_review``); a field that parsed must intersect the
  configured list.
* Bands are canonical lower-case (``40m``, ``70cm``), modes are canonical upper-case (``CW``, ``FT8``);
  the configured include lists are normalised the same way, so ``Digi`` or ``HF`` work in config too.

Config loading lives in ``main``; this module only builds a ``FilterConfig`` from plain values.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from .parse import Contest, Details, Listed

KNOWN_MODES = frozenset({"CW", "SSB", "FT8", "FT4", "DIGITAL", "RTTY", "FM", "AM", "PSK", "SSTV"})
KNOWN_BANDS = frozenset(
    {"160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "4m", "2m", "70cm", "23cm"}
)

_MODE_ALIASES = {
    "DIGI": "DIGITAL",
    "DIG": "DIGITAL",
    "PHONE": "SSB",
    "PSK31": "PSK",
    "PSK63": "PSK",
    "PSK125": "PSK",
}
_FT8_SHORT_RE = re.compile(r"\bFT8\s*/\s*4\b", re.IGNORECASE)
_MODE_SPLIT_RE = re.compile(r"[/,;+\s]+")

_BAND_SPLIT_RE = re.compile(r"[,;/+]|\band\b", re.IGNORECASE)
_BAND_METRES_RE = re.compile(r"(\d{1,4})\s*-?\s*(?:m|meters?|metres?)?(?:\s+only)?", re.IGNORECASE)
_BAND_CM_RE = re.compile(r"(\d{1,4})\s*-?\s*cm(?:\s+only)?", re.IGNORECASE)
_BAND_GROUP_RE = re.compile(r"(hf|low\s*band|vhf|uhf)(?:\s+only)?", re.IGNORECASE)
_BAND_GROUPS = {
    "hf": ("160m", "80m", "40m", "20m", "15m", "10m"),
    "lowband": ("160m", "80m", "40m"),
    "vhf": ("6m", "2m"),
    "uhf": ("70cm",),
}


@dataclass(frozen=True)
class TagRule:
    pattern: re.Pattern[str]
    label: str


@dataclass(frozen=True)
class FilterConfig:
    days_ahead: int
    modes_include: frozenset[str]
    bands_include: frozenset[str]
    exclude_patterns: tuple[re.Pattern[str], ...]
    always_patterns: tuple[re.Pattern[str], ...]
    tags: tuple[TagRule, ...]


def _compile(pattern: str, where: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"invalid regex {pattern!r} in {where}: {exc}") from None


def canon_mode(token: str) -> str:
    token = token.strip().upper()
    return _MODE_ALIASES.get(token, token)


def build_filter_config(
    days_ahead: int,
    modes_include: Iterable[str],
    bands_include: Iterable[str],
    exclude_patterns: Iterable[str] = (),
    always_patterns: Iterable[str] = (),
    tags: Iterable[Mapping[str, str]] = (),
) -> FilterConfig:
    """Build a ``FilterConfig`` from plain config values; an invalid regex raises ``ValueError``."""
    tag_rules: list[TagRule] = []
    for entry in tags:
        try:
            match, label = entry["match"], entry["label"]
        except KeyError as exc:
            raise ValueError(f"tags.manual entry {dict(entry)!r} lacks {exc.args[0]!r}") from None
        tag_rules.append(TagRule(_compile(match, "tags.manual"), label))
    bands: set[str] = set()
    for raw in bands_include:
        parsed, _ = _parse_bands(raw)
        bands |= parsed or {raw.strip().lower()}
    return FilterConfig(
        days_ahead=int(days_ahead),
        modes_include=frozenset(canon_mode(m) for m in modes_include),
        bands_include=frozenset(bands),
        exclude_patterns=tuple(_compile(p, "exclude.name_patterns") for p in exclude_patterns),
        always_patterns=tuple(_compile(p, "include.always") for p in always_patterns),
        tags=tuple(tag_rules),
    )


# --- normalisation ----------------------------------------------------------------------------


def _mode_tokens(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    expanded = _FT8_SHORT_RE.sub("FT8 FT4", raw)
    tokens = (canon_mode(t.strip("()")) for t in _MODE_SPLIT_RE.split(expanded))
    return frozenset(t for t in tokens if t)


def normalise_modes(raw: str | None) -> frozenset[str] | None:
    """Canonical mode tokens (unrecognised ones kept upper-cased); ``None`` if none is recognised."""
    tokens = _mode_tokens(raw)
    return tokens if tokens & KNOWN_MODES else None


def _parse_bands(raw: str | None) -> tuple[frozenset[str], bool]:
    """Recognised bands and whether any segment of ``raw`` was not recognised."""
    found: set[str] = set()
    unknown = False
    for segment in _BAND_SPLIT_RE.split(" ".join((raw or "").split())):
        segment = segment.strip()
        if not segment:
            continue
        if m := _BAND_CM_RE.fullmatch(segment):
            found.add(f"{int(m.group(1))}cm")
        elif m := _BAND_METRES_RE.fullmatch(segment):
            found.add(f"{int(m.group(1))}m")
        elif m := _BAND_GROUP_RE.fullmatch(segment):
            found.update(_BAND_GROUPS[re.sub(r"\s+", "", m.group(1).lower())])
        else:
            unknown = True
    return frozenset(found), unknown


def normalise_bands(raw: str | None) -> frozenset[str] | None:
    """Canonical band tokens (``40m``, ``70cm``); ``None`` if nothing is recognised."""
    found, _ = _parse_bands(raw)
    return found or None


# --- stages -----------------------------------------------------------------------------------


def _always(name: str, cfg: FilterConfig) -> bool:
    """The single ``include.always`` rule, used by both stages."""
    return any(p.search(name) for p in cfg.always_patterns)


def cheap_filter(listed: list[Listed], cfg: FilterConfig, now: datetime) -> list[Listed]:
    """Stage 1: time window, then name exclusion (``include.always`` never overrides the window)."""
    horizon = now + timedelta(days=cfg.days_ahead)
    kept: list[Listed] = []
    for item in listed:
        windows = tuple(w for w in item.windows if w.end > now and w.start <= horizon)
        if not windows:
            continue
        excluded = any(p.search(item.name) for p in cfg.exclude_patterns)
        if excluded and not _always(item.name, cfg):
            continue
        kept.append(replace(item, windows=windows))
    return kept


def manual_tags(name: str, cfg: FilterConfig) -> tuple[str, ...]:
    """Labels of the ``tags.manual`` rules matching ``name``, in config order, without repeats."""
    labels: list[str] = []
    for rule in cfg.tags:
        if rule.pattern.search(name) and rule.label not in labels:
            labels.append(rule.label)
    return tuple(labels)


def detail_filter(listed: Listed, details: Details | None, cfg: FilterConfig) -> Contest | None:
    """Stage 2: ``None`` when the details rule the contest out, else the ``Contest``."""
    mode_tokens = _mode_tokens(details.modes_raw if details else None)
    modes = mode_tokens & KNOWN_MODES
    bands, bands_partial = _parse_bands(details.bands_raw if details else None)
    needs_review = not modes or not bands or len(modes) != len(mode_tokens) or bands_partial
    # Missing, unparseable or partly unknown details are never grounds for dropping a contest.
    if not needs_review and not _always(listed.name, cfg):
        if not modes & cfg.modes_include or not bands & cfg.bands_include:
            return None
    return Contest(
        id=listed.id,
        name=listed.name,
        windows=listed.windows,
        details=details,
        modes=modes,
        bands=bands,
        tags=manual_tags(listed.name, cfg),
        needs_review=needs_review,
    )

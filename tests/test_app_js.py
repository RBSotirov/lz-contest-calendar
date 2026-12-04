import html
import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from conftest import FIXTURE_NOW
from lzcc.parse import Contest, Occurrence, Window
from lzcc.render import UTC_ZONES, RenderStatus, render_pages

ROOT = Path(__file__).parent.parent
JS_TEST = ROOT / "tests" / "js" / "app_logic.test.js"
CFG = {"timezone": "Europe/Sofia", "title": "Contests"}
NOW = FIXTURE_NOW
DAY = datetime(2026, 12, 1, tzinfo=UTC)


def _occs(cid: str, name: str, *spans: tuple[datetime, int]) -> list[Occurrence]:
    windows = tuple(Window(start, start + timedelta(hours=hours)) for start, hours in spans)
    contest = Contest(cid, name, windows, None, frozenset({"CW"}), frozenset({"40m"}))
    return [Occurrence(contest, w) for w in windows]


def _occurrences() -> list[Occurrence]:
    hour = timedelta(hours=1)
    return [
        # one card with three sessions, and one that crosses Sofia midnight into the next day
        *_occs("7", "Multi Session", (DAY + 13 * hour, 2), (DAY + 17 * hour, 2), (DAY + 21 * hour, 2)),
        *_occs("8", "Overnight", (DAY + 21 * hour, 4), (DAY + 45 * hour, 2)),
        # running now, ended, same start as another card (name tie-break), and a distant one
        *_occs("9", "Running", (NOW - 3 * hour, 6)),
        *_occs("10", "Ended", (NOW - 9 * hour, 2)),
        *_occs("12", "Alpha Tie", (DAY + 13 * hour, 1)),
        *_occs("11", "Zulu Tie", (DAY + 13 * hour, 1)),
        *_occs("13", "Far Away", (DAY + 24 * 20 * hour, 24)),
    ]


def _first(pattern: str, text: str) -> str:
    match = re.search(pattern, text, re.S)
    assert match, pattern
    return match.group(1)


def _extract(html_text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (sessions, days) read back from the card and slot markup of a rendered page."""
    sessions: list[dict[str, Any]] = []
    days: list[dict[str, Any]] = []
    for date, body in re.findall(r'<section class="day" data-date="([\d-]+)">(.*?)</section>', html_text, re.S):
        cards = []
        for card in re.findall(r'<details class="card".*?</details>', body, re.S):
            cid = _first(r'data-contest="([^"]+)"', card)
            name = html.unescape(_first(r'<span class="name">(.*?)</span>', card))
            slots = [
                {"start": int(s), "end": int(e)}
                for s, e in re.findall(r'<li class="slot" data-start="(\d+)" data-end="(\d+)"', card)
            ]
            sessions.extend({"id": cid, "name": name, **slot} for slot in slots)
            cards.append({"id": cid, "slots": slots})
        days.append({"date": date, "cards": cards})
    return sessions, days


def test_extract_reads_the_rendered_markup() -> None:
    page = render_pages(_occurrences(), CFG, NOW, RenderStatus(last_refresh=NOW))["en/index.html"].decode("utf-8")
    sessions, days = _extract(page)
    assert {s["id"] for s in sessions} == {"7", "8", "9", "11", "12", "13"}  # "Ended" is not rendered
    assert sum(len(c["slots"]) for d in days for c in d["cards"]) == len(sessions)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_js_logic_matches_server_grouping(tmp_path: Path) -> None:
    page = render_pages(_occurrences(), CFG, NOW, RenderStatus(last_refresh=NOW))["en/index.html"].decode("utf-8")
    sessions, days = _extract(page)
    parity = tmp_path / "parity.json"
    parity.write_text(
        json.dumps(
            {
                "tz": CFG["timezone"],
                "nowMs": int(NOW.timestamp() * 1000),
                "sessions": sessions,
                "days": days,
                "refresh": {
                    "iso": _first(r'<time datetime="([^"]+)"', page),
                    "text": _first(r'<time datetime="[^"]+">(.*?)</time>', page),
                },
                "utcZones": sorted(UTC_ZONES),
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(["node", str(JS_TEST), str(parity)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr

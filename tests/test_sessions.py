from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from conftest import FIXTURE_NOW
from lzcc.parse import Contest, Occurrence, Window
from lzcc.render import RenderStatus, render_pages

CFG = {"timezone": "Europe/Sofia", "title": "Contests"}
NOW = FIXTURE_NOW  # 2026-11-30 12:01:52Z == 14:01 in Sofia
DAY = datetime(2026, 12, 1, tzinfo=UTC)


def _windows(*hours: int, day: datetime = DAY, length: int = 2) -> tuple[Window, ...]:
    return tuple(Window(day + timedelta(hours=h), day + timedelta(hours=h + length)) for h in hours)


def _occs(cid: str, name: str, windows: tuple[Window, ...]) -> list[Occurrence]:
    contest = Contest(cid, name, windows, None, frozenset({"CW"}), frozenset({"40m"}))
    return [Occurrence(contest, w) for w in windows]


def _page(occs: list[Occurrence], now: datetime = NOW, lang: str = "en/index.html") -> str:
    return render_pages(occs, CFG, now, RenderStatus(last_refresh=NOW))[lang].decode("utf-8")


def _cards(html: str) -> list[str]:
    return re.findall(r'<details class="card".*?</details>', html, re.S)


def test_sessions_of_one_contest_on_one_day_form_one_card() -> None:
    html = _page(_occs("7", "Multi Session", _windows(13, 17, 21)))
    (card,) = _cards(html)
    assert len(re.findall(r'<li class="slot"', card)) == 3
    assert 'data-contest="7"' in card
    assert f'data-start="{int((DAY + timedelta(hours=13)).timestamp())}"' in card
    assert f'data-end="{int((DAY + timedelta(hours=23)).timestamp())}"' in card
    assert '<span class="times-local">15:00, 19:00, 23:00</span>' in card
    assert '<span class="times-utc">13:00, 17:00, 21:00</span>' in card


def test_slot_items_carry_ranges_and_their_own_calendar_links() -> None:
    (card,) = _cards(_page(_occs("7", "Multi Session", _windows(13, 17))))
    slots = re.findall(r'<li class="slot" data-start="(\d+)" data-end="(\d+)">(.*?)</li>', card, re.S)
    assert [(int(s), int(e)) for s, e, _ in slots] == [
        (int((DAY + timedelta(hours=h)).timestamp()), int((DAY + timedelta(hours=h + 2)).timestamp())) for h in (13, 17)
    ]
    first, second = (body for _, _, body in slots)
    assert '<span class="slot-local">1 Dec 15:00 – 1 Dec 17:00</span>' in first
    assert '<span class="slot-utc">1 Dec 13:00 – 1 Dec 15:00</span>' in first
    assert "Add to Google Calendar 15:00</a>" in first
    assert "Add to Google Calendar 19:00</a>" in second
    assert "calendar.google.com" in first and first != second


def test_single_slot_card_keeps_the_range_text() -> None:
    (card,) = _cards(_page(_occs("7", "Solo", _windows(13))))
    assert '<span class="times">15:00–17:00 · UTC 13:00–15:00</span>' in card
    assert "Add to Google Calendar</a>" in card
    assert "Duration" in card


def test_duration_row_only_when_all_slots_are_equal() -> None:
    equal = _page(_occs("7", "Equal", _windows(13, 17)))
    assert "<dt>Duration</dt><dd>2 h</dd>" in equal
    contest_windows = (
        Window(DAY + timedelta(hours=13), DAY + timedelta(hours=15)),
        Window(DAY + timedelta(hours=17), DAY + timedelta(hours=18)),
    )
    unequal = _page(_occs("7", "Unequal", contest_windows))
    assert "<dt>Duration</dt>" not in unequal


def test_badge_is_live_when_inside_a_later_slot() -> None:
    now = DAY + timedelta(hours=18)  # inside slot 2 (17:00-19:00Z)
    (card,) = _cards(_page(_occs("7", "Multi", _windows(13, 17, 21)), now=now))
    assert 'data-state="live">live now<' in card


def test_badge_counts_down_to_the_next_slot_between_sessions() -> None:
    now = DAY + timedelta(hours=19, minutes=30)  # slot 2 ended, slot 3 starts 21:00Z
    (card,) = _cards(_page(_occs("7", "Multi", _windows(13, 17, 21)), now=now))
    assert 'data-state="soon">starts in 1 h<' in card
    assert card.count('<li class="slot"') == 1  # ended sessions are dropped


def test_windows_on_different_days_make_separate_cards() -> None:
    windows = _windows(13) + _windows(13, day=DAY + timedelta(days=1))
    html = _page(_occs("7", "Two Days", windows))
    assert len(_cards(html)) == 2
    assert html.count('<section class="day"') == 2


def test_different_contests_on_one_day_are_not_merged() -> None:
    occs = _occs("7", "Alpha", _windows(13)) + _occs("8", "Beta", _windows(15))
    cards = _cards(_page(occs))
    assert len(cards) == 2
    assert 'data-contest="7"' in cards[0] and 'data-contest="8"' in cards[1]


def _utc_page(occs: list[Occurrence], zone: str = "UTC") -> str:
    cfg = {"timezone": zone, "title": "Contests"}
    return render_pages(occs, cfg, NOW, RenderStatus(last_refresh=NOW))["en/index.html"].decode("utf-8")


@pytest.mark.parametrize("zone", ["UTC", "Etc/UTC"])
def test_utc_site_zone_shows_a_single_card_time_once(zone: str) -> None:
    (card,) = _cards(_utc_page(_occs("7", "Solo", _windows(13)), zone))
    assert '<span class="times">13:00–15:00 UTC</span>' in card
    assert "· UTC" not in card
    assert '<dt class="when">UTC</dt><dd class="when">1 Dec 13:00 – 1 Dec 15:00</dd>' in card
    assert "Local time" not in card
    assert '<span class="slot-utc">1 Dec 13:00 – 1 Dec 15:00</span> UTC' in card
    assert "slot-local" not in card


def test_utc_site_zone_shows_session_times_once() -> None:
    (card,) = _cards(_utc_page(_occs("7", "Multi", _windows(13, 17))))
    assert '<span class="times"><span class="times-utc">13:00, 17:00</span> UTC</span>' in card
    assert "times-local" not in card and "slot-local" not in card
    assert "Add to Google Calendar 17:00</a>" in card


def test_other_site_zone_keeps_both_times() -> None:
    (card,) = _cards(_utc_page(_occs("7", "Solo", _windows(13)), "Europe/London"))
    assert '<span class="times">13:00–15:00 · UTC 13:00–15:00</span>' in card
    assert '<dt class="when">Local time</dt>' in card


def test_bulgarian_slot_label_is_localised() -> None:
    (card,) = _cards(_page(_occs("7", "Multi", _windows(13, 17)), lang="index.html"))
    assert "Add to Google Calendar" not in card
    assert card.count('<li class="slot"') == 2

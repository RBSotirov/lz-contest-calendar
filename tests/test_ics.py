from __future__ import annotations

from datetime import UTC, datetime, timedelta

from icalendar import Calendar

from lzcc.ics import build_ics
from lzcc.parse import Contest, Details, Occurrence, Window

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _window(day: int, hour: int = 0) -> Window:
    start = datetime(2026, 12, day, hour, tzinfo=UTC)
    return Window(start, start + timedelta(hours=2))


def _occ(
    cid: str = "100",
    name: str = "Test Contest",
    window: Window | None = None,
    modes: frozenset[str] = frozenset({"FT8", "CW"}),
    bands: frozenset[str] = frozenset({"40m", "20m"}),
    rules_url: str | None = "https://example.org/rules",
) -> Occurrence:
    contest = Contest(
        id=cid,
        name=name,
        windows=(window or _window(5),),
        details=Details(rules_url=rules_url),
        modes=modes,
        bands=bands,
    )
    return Occurrence(contest, window or _window(5))


def _events(data: bytes) -> list:
    return Calendar.from_ical(data).walk("VEVENT")


def test_calendar_header_and_event_count() -> None:
    occs = [_occ("1"), _occ("2", window=_window(6)), _occ("3", window=_window(7))]
    data = build_ics(occs, NOW)
    assert isinstance(data, bytes)
    cal = Calendar.from_ical(data)
    assert str(cal["VERSION"]) == "2.0"
    assert str(cal["PRODID"])
    assert str(cal["X-WR-CALNAME"])
    assert len(_events(data)) == 3


def test_times_are_utc() -> None:
    (ev,) = _events(build_ics([_occ()], NOW))
    for key in ("DTSTART", "DTEND", "DTSTAMP"):
        assert ev[key].dt.utcoffset() == timedelta(0)
    assert ev["DTSTART"].dt == datetime(2026, 12, 5, tzinfo=UTC)
    assert ev["DTEND"].dt == datetime(2026, 12, 5, 2, tzinfo=UTC)
    assert ev["DTSTAMP"].dt == NOW


def test_uid_stable_across_order_and_now() -> None:
    a, b = _occ("1"), _occ("2", window=_window(6))
    first = build_ics([a, b], NOW)
    second = build_ics([b, a], NOW + timedelta(hours=3))
    assert [str(e["UID"]) for e in _events(first)] == [str(e["UID"]) for e in _events(second)]
    assert all(str(e["UID"]).endswith("@lz-contest-calendar") for e in _events(first))


def test_output_independent_of_input_order() -> None:
    a, b = _occ("1"), _occ("2", window=_window(6))
    assert build_ics([a, b], NOW) == build_ics([b, a], NOW)


def test_windows_of_one_contest_have_different_uids() -> None:
    first, second = _occ("7", window=_window(5)), _occ("7", window=_window(12))
    uids = {str(e["UID"]) for e in _events(build_ics([first, second], NOW))}
    assert len(uids) == 2


def test_url_only_for_safe_links() -> None:
    cases = {
        "https://example.org/rules": True,
        "javascript:alert(1)": False,
        "/relative/rules": False,
        None: False,
    }
    for url, expected in cases.items():
        (ev,) = _events(build_ics([_occ(rules_url=url)], NOW))
        assert ("URL" in ev) is expected, url
        if expected:
            assert str(ev["URL"]) == url
        else:
            assert "javascript" not in str(ev["DESCRIPTION"])


def test_no_details_object_is_tolerated() -> None:
    contest = Contest(id="5", name="Bare", windows=(_window(5),))
    (ev,) = _events(build_ics([Occurrence(contest, _window(5))], NOW))
    assert "URL" not in ev
    assert str(ev["SUMMARY"]) == "Bare"


def test_summary_modes_sorted_or_absent() -> None:
    (ev,) = _events(build_ics([_occ(name="Foo", modes=frozenset({"FT8", "CW"}))], NOW))
    assert str(ev["SUMMARY"]) == "Foo (CW, FT8)"
    (ev,) = _events(build_ics([_occ(name="Foo", modes=frozenset())], NOW))
    assert str(ev["SUMMARY"]) == "Foo"


def test_description_lists_modes_bands_and_links() -> None:
    (ev,) = _events(build_ics([_occ("562")], NOW))
    lines = str(ev["DESCRIPTION"]).split("\n")
    assert any("CW, FT8" in line for line in lines)
    assert any("20m, 40m" in line or "40m, 20m" in line for line in lines)
    assert any("https://example.org/rules" in line for line in lines)
    assert "https://www.contestcalendar.com/contestdetails.php?ref=562" in lines[-1]


def test_name_with_special_characters_round_trips() -> None:
    name = "A;B,C\nD\\E"
    (ev,) = _events(build_ics([_occ(name=name, modes=frozenset())], NOW))
    assert str(ev["SUMMARY"]) == name


def test_no_token_or_secret_markers() -> None:
    assert b"token" not in build_ics([_occ()], NOW).lower()


def _extra_occ(**overrides: object) -> Occurrence:
    fields: dict = {
        "id": "extra-0123456789ab",
        "name": "Local Contest",
        "windows": (_window(6),),
        "details": Details(),
        "modes": frozenset({"CW"}),
        "bands": frozenset({"80m"}),
        "organizer": "Radio Club Example",
        "log_deadline_hours": 48,
        "source_url": "https://bfra.bg/node/115",
        "is_extra": True,
    }
    fields.update(overrides)
    return Occurrence(Contest(**fields), _window(6))


def test_extra_event_has_source_and_organizer_but_no_wa7bnm_line() -> None:
    (ev,) = _events(build_ics([_extra_occ(notes="Bring a hat")], NOW))
    lines = str(ev["DESCRIPTION"]).split("\n")
    assert "Organizer: Radio Club Example" in lines
    assert "Log deadline: 48 h after the end" in lines
    assert "Source: https://bfra.bg/node/115" in lines
    assert lines[-1] == "Notes: Bring a hat"
    assert not any("WA7BNM" in line or "contestcalendar" in line for line in lines)
    assert str(ev["URL"]) == "https://bfra.bg/node/115"


def test_extra_url_prefers_rules_and_uid_is_stable() -> None:
    occ = _extra_occ(details=Details(rules_url="https://example.org/rules"))
    (first,) = _events(build_ics([occ], NOW))
    (second,) = _events(build_ics([occ], NOW + timedelta(days=1)))
    assert str(first["URL"]) == "https://example.org/rules"
    assert str(first["UID"]) == str(second["UID"])


def test_wa7bnm_event_is_unchanged_except_for_merged_notes() -> None:
    plain = _occ("562")
    (before,) = _events(build_ics([plain], NOW))
    lines = str(before["DESCRIPTION"]).split("\n")
    assert not any(line.startswith(("Organizer:", "Source:", "Notes:", "Log deadline:")) for line in lines)
    merged = Occurrence(Contest(**{**plain.contest.__dict__, "notes": "From the club"}), plain.window)
    (after,) = _events(build_ics([merged], NOW))
    assert str(after["DESCRIPTION"]).split("\n") == [*lines, "Notes: From the club"]


def test_multi_window_contest_emits_one_event_per_window() -> None:
    windows = (_window(5, 13), _window(5, 17), _window(5, 21))
    contest = Contest(id="9", name="Multi", windows=windows, details=Details(), modes=frozenset(), bands=frozenset())
    events = _events(build_ics([Occurrence(contest, w) for w in windows], NOW))
    assert len(events) == 3
    assert len({str(e["UID"]) for e in events}) == 3

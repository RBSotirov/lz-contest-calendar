from datetime import UTC, datetime, timedelta

import pytest

from conftest import FIXTURE_NOW, load_fixture
from lzcc.parse import (
    Details,
    Listed,
    ParseStats,
    WeeklyEntry,
    Window,
    https_url,
    join_weekly,
    parse_details,
    parse_fivewk,
    parse_weekly,
    parse_weekly_entries,
    parse_windows,
    safe_url,
)


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def w(start: tuple[int, ...], end: tuple[int, ...]) -> Window:
    return Window(utc(*start), utc(*end))


# --- parse_windows ----------------------------------------------------------------------------


def test_single_window_weekly_form() -> None:
    assert parse_windows("0000Z-0100Z, Monday ( Nov 30)", FIXTURE_NOW) == [w((2026, 11, 30, 0), (2026, 11, 30, 1))]


def test_single_window_plain_date() -> None:
    assert parse_windows("0000Z-0300Z, Dec 3", FIXTURE_NOW) == [w((2026, 12, 3, 0), (2026, 12, 3, 3))]


def test_midnight_crossing_same_day_form() -> None:
    assert parse_windows("2300Z-0100Z, Friday ( Dec 4)", FIXTURE_NOW) == [w((2026, 12, 4, 23), (2026, 12, 5, 1))]


def test_to_form_crossing_midnight() -> None:
    assert parse_windows("2200Z, Dec 4 to 1600Z, Dec 6", FIXTURE_NOW) == [w((2026, 12, 4, 22), (2026, 12, 6, 16))]


def test_to_form_with_2400z_end() -> None:
    assert parse_windows("0000Z, Dec 12 to 2400Z, Dec 13", FIXTURE_NOW) == [w((2026, 12, 12), (2026, 12, 14))]


@pytest.mark.parametrize(
    "text",
    [
        "0000Z-0100Z, Dec 3 and<br/>&nbsp; 0200Z-0300Z, Dec 4",
        "0000Z-0100Z, Dec 3 and\n\xa0 0200Z-0300Z, Dec 4",
        "0000Z-0100Z, Dec 3 and 0200Z-0300Z, Dec 4",
    ],
)
def test_multi_window_separators(text: str) -> None:
    assert parse_windows(text, FIXTURE_NOW) == [
        w((2026, 12, 3, 0), (2026, 12, 3, 1)),
        w((2026, 12, 4, 2), (2026, 12, 4, 3)),
    ]


def test_multi_window_with_mode_suffixes() -> None:
    text = (
        "1800Z-1900Z, Dec 3 (CW) and<br/>&nbsp; 1900Z-2000Z, Dec 3 (SSB) and<br/>&nbsp; "
        "2000Z-2100Z, Dec 3 (FM) and<br/>&nbsp; 2100Z-2200Z, Dec 3 (Dig)"
    )
    got = parse_windows(text, FIXTURE_NOW)
    assert [x.start.hour for x in got] == [18, 19, 20, 21]
    assert all(x.end - x.start == timedelta(hours=1) for x in got)


def test_unparseable_part_is_counted_and_others_kept() -> None:
    stats = ParseStats()
    got = parse_windows("0000Z-0100Z, Dec 3 and<br/>garbage and<br/>0200Z-0300Z, Foo 4", FIXTURE_NOW, stats)
    assert got == [w((2026, 12, 3, 0), (2026, 12, 3, 1))]
    assert stats.warnings == 2


def test_invalid_clock_is_a_warning() -> None:
    stats = ParseStats()
    assert parse_windows("2500Z-2600Z, Dec 3", FIXTURE_NOW, stats) == []
    assert stats.warnings == 1


def test_year_rollover_start_in_december_now_in_january() -> None:
    now = utc(2027, 1, 2, 12)
    assert parse_windows("2300Z, Dec 31 to 0100Z, Jan 1", now) == [w((2026, 12, 31, 23), (2027, 1, 1, 1))]


def test_year_rollover_start_in_january_now_in_december() -> None:
    now = utc(2026, 12, 30, 12)
    assert parse_windows("0100Z-0200Z, Jan 2", now) == [w((2027, 1, 2, 1), (2027, 1, 2, 2))]


def test_end_before_start_month_rolls_into_next_year() -> None:
    now = utc(2026, 12, 30, 12)
    assert parse_windows("2200Z, Dec 31 to 1600Z, Jan 2", now) == [w((2026, 12, 31, 22), (2027, 1, 2, 16))]


def test_feb_29_only_in_leap_year() -> None:
    assert parse_windows("0000Z-0100Z, Feb 29", utc(2028, 3, 1)) == [w((2028, 2, 29, 0), (2028, 2, 29, 1))]


# --- fixtures: 5-week list --------------------------------------------------------------------


def test_parse_fivewk_fixture() -> None:
    stats = ParseStats()
    listed = {x.id: x for x in parse_fivewk(load_fixture("fivewkcal.html"), FIXTURE_NOW, stats)}
    assert stats.warnings == 0
    assert list(listed) == ["681", "44", "193", "699", "562", "194", "199", "713"]
    assert listed["681"].name == "K1USN Slow Speed Test"
    assert listed["681"].windows == (
        w((2026, 11, 30, 0), (2026, 11, 30, 1)),
        w((2026, 12, 4, 20), (2026, 12, 4, 21)),
    )
    assert listed["44"].windows == (w((2026, 12, 4, 2, 30), (2026, 12, 4, 3)),)
    assert listed["193"].name == "QRP ARCI Topband Sprint"
    assert listed["699"].name == "Walk for the Bacon QRP Contest"
    assert listed["699"].windows == (
        w((2026, 12, 3, 0), (2026, 12, 3, 1)),
        w((2026, 12, 4, 2), (2026, 12, 4, 3)),
    )
    assert [x.start.hour for x in listed["562"].windows] == [18, 19, 20, 21]
    assert listed["194"].name == "ARRL 160-Meter Contest"
    assert listed["194"].windows == (w((2026, 12, 4, 22), (2026, 12, 6, 16)),)
    assert listed["199"].windows == (w((2026, 12, 12), (2026, 12, 14)),)
    assert listed["713"].windows == (w((2026, 12, 17, 19), (2026, 12, 17, 20)),)


def _row(ref: str, name: str, when: str) -> str:
    return (
        f'<tr><td><span class="expandlink"><a href="contestdetails.php?ref={ref}">+</a></span> {name}</td>'
        f"<td>{when}</td></tr>"
    )


@pytest.mark.parametrize("bad_id", ["abc", "12a", "../etc", "1%0A2", ""])
def test_non_numeric_id_is_skipped_and_counted(bad_id: str) -> None:
    html = "<table>" + _row(bad_id, "Evil", "0000Z-0100Z, Dec 3") + _row("5", "Good", "0000Z-0100Z, Dec 3") + "</table>"
    stats = ParseStats()
    listed = parse_fivewk(html, FIXTURE_NOW, stats)
    assert [x.id for x in listed] == ["5"]
    assert stats.warnings == 1


def test_href_urlparse_rejects_is_skipped_and_counted() -> None:
    bad = (
        '<tr><td><span><a href="http://[bad/contestdetails.php?ref=905">+</a></span> Evil</td>'
        "<td>0000Z-0100Z, Dec 3</td></tr>"
    )
    html = "<table>" + bad + _row("5", "Good", "0000Z-0100Z, Dec 3") + "</table>"
    stats = ParseStats()
    listed = parse_fivewk(html, FIXTURE_NOW, stats)
    assert [x.id for x in listed] == ["5"]
    assert stats.warnings == 1


def test_contest_without_parseable_window_is_dropped() -> None:
    html = "<table>" + _row("7", "No time", "TBD") + "</table>"
    stats = ParseStats()
    assert parse_fivewk(html, FIXTURE_NOW, stats) == []
    assert stats.warnings == 2  # the bad part, then the dropped contest


def test_legend_link_without_ref_is_ignored() -> None:
    html = '<table><tr><td><a href="contestdetails.php">+</a></td></tr></table>'
    stats = ParseStats()
    assert parse_fivewk(html, FIXTURE_NOW, stats) == []
    assert stats.warnings == 0


# --- fixtures: detail pages -------------------------------------------------------------------


def test_parse_details_fixtures() -> None:
    assert parse_details(load_fixture("details_562.html")) == Details(
        modes_raw="CW, SSB, FM, Digital",
        bands_raw="10m Only",
        rules_url="https://nrau.net/nrau-contests-in-general/",
        exchange="RS(T) + 6-character grid square",
        sponsor=None,
    )
    d194 = parse_details(load_fixture("details_194.html"))
    assert d194.modes_raw == "CW"
    assert d194.bands_raw == "160m Only"
    assert d194.rules_url == "http://www.arrl.org/160-meter"
    assert d194.exchange == "W/VE: RST + ARRL/RAC Section / DX: RST"
    d681 = parse_details(load_fixture("details_681.html"))
    assert d681.modes_raw == "CW"
    assert d681.bands_raw == "160, 80, 40, 20, 15, 10m"
    assert d681.rules_url == "http://www.k1usn.com/sst.html"
    assert d681.exchange == "Maximum 20 wpm / Name + (state/province/country)"


def test_parse_details_sponsor_and_placeholders() -> None:
    html = (
        '<table><tr><td></td><td class="blightblue twhite">Sponsor:</td><td>Some Club</td></tr>'
        '<tr><td></td><td class="blightblue twhite">Exchange:</td><td>(none)</td></tr>'
        '<tr><td></td><td class="blightblue twhite">Find rules at:</td>'
        '<td><a href="javascript:alert(1)">x</a></td></tr></table>'
    )
    d = parse_details(html)
    assert d.sponsor == "Some Club"
    assert d.exchange is None
    assert d.rules_url is None
    assert d.modes_raw is None and d.bands_raw is None


# --- fixtures: 8-day page ---------------------------------------------------------------------


def test_parse_weekly_fixture() -> None:
    weekly = parse_weekly(load_fixture("weeklycont.html"), FIXTURE_NOW)
    assert list(weekly) == ["20453", "20922", "21105", "21059", "21001", "21019", "21033"]
    assert weekly["20453"].modes_raw == "CW, Phone, Digital"
    assert weekly["20453"].bands_raw == "50-1296 MHz"
    assert weekly["20453"].rules_url == "https://www.arrl.org/eme-contest"
    assert weekly["20922"].bands_raw == "160, 80, 40, 20, 15, 10m"
    assert weekly["20922"].rules_url == "http://www.k1usn.com/sst.html"
    assert weekly["21105"].rules_url == "https://ncccsprint.com/rules.html"
    # The detail rows of one entry must not leak into the next one.
    assert weekly["21019"].modes_raw == "CW"
    assert weekly["21019"].bands_raw == "160m Only"


def test_parse_weekly_entries_names_and_windows() -> None:
    stats = ParseStats()
    entries = {e.anchor: e for e in parse_weekly_entries(load_fixture("weeklycont.html"), FIXTURE_NOW, stats)}
    assert stats.warnings == 0
    assert entries["20453"].name == "ARRL EME Contest"
    assert entries["20453"].windows == (w((2026, 11, 28), (2026, 11, 29, 23, 59)),)
    assert entries["20922"].windows == (w((2026, 11, 30, 0), (2026, 11, 30, 1)),)
    assert len(entries["21001"].windows) == 4
    assert entries["21019"].windows == (w((2026, 12, 4, 22), (2026, 12, 6, 16)),)


def test_join_ids_fixture() -> None:
    listed = parse_fivewk(load_fixture("fivewkcal.html"), FIXTURE_NOW)
    entries = parse_weekly_entries(load_fixture("weeklycont.html"), FIXTURE_NOW)
    weekly = parse_weekly(load_fixture("weeklycont.html"), FIXTURE_NOW)
    # The 8-day anchors are per-occurrence instance IDs: no ID is shared with the 5-week list.
    assert not {x.id for x in listed} & set(weekly)
    joined = join_weekly(listed, entries)
    assert set(joined) == {"681", "44", "562", "194", "193"}
    assert joined["681"] == weekly["20922"]
    assert joined["44"] == weekly["21105"]
    assert joined["562"] == weekly["21001"]
    assert joined["194"] == weekly["21019"]
    assert joined["193"] == weekly["21033"]
    # Only in the 5-week page, or already ended in the 8-day page: no join.
    assert not {"199", "713", "699"} & set(joined)


def test_join_tolerates_trailing_parenthetical_in_name() -> None:
    win = w((2026, 12, 3, 0), (2026, 12, 3, 1))
    det = Details(modes_raw="CW")
    joined = join_weekly([Listed("9", "CWops Test", (win,))], [WeeklyEntry("1", "CWops Test (CWT)", (win,), det)])
    assert joined == {"9": det}


def test_weekly_non_numeric_anchor_is_skipped_and_counted() -> None:
    html = '<table><tr><td colspan="3" class="bgray"><strong><a name="x1">Evil</a>: 0000Z-0100Z, Dec 3</strong></td></tr></table>'
    stats = ParseStats()
    assert parse_weekly(html, FIXTURE_NOW, stats) == {}
    assert stats.warnings == 1


def test_weekly_entry_without_strong_or_row_is_skipped_and_counted() -> None:
    no_strong = '<table><tr><td class="bgray"><a name="5">X</a></td></tr></table>'
    no_row = '<td class="bgray"><strong><a name="5">X</a>: 0000Z-0100Z, Dec 3</strong></td>'
    for html in (no_strong, no_row):
        stats = ParseStats()
        assert parse_weekly(html, FIXTURE_NOW, stats) == {}
        assert stats.warnings == 1


def test_overlong_ids_are_skipped_and_counted() -> None:
    long_id = "1" * 300
    stats = ParseStats()
    assert parse_fivewk("<table>" + _row(long_id, "Evil", "0000Z-0100Z, Dec 3") + "</table>", FIXTURE_NOW, stats) == []
    assert stats.warnings == 1
    html = f'<table><tr><td class="bgray"><strong><a name="{long_id}">Evil</a>: 0000Z-0100Z, Dec 3</strong></td></tr></table>'
    stats = ParseStats()
    assert parse_weekly(html, FIXTURE_NOW, stats) == {}
    assert stats.warnings == 1


# --- safe_url ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "data:text/html,x",
        "/relative/path",
        "relative.html",
        "//evil.example/x",
        "https://",
        "https://example.com/a b",
        "https://example.com/\r\nX: y",
        "",
        None,
    ],
)
def test_safe_url_rejects(url: str | None) -> None:
    assert safe_url(url) is None


@pytest.mark.parametrize("url", ["https://example.com/rules", "http://www.arrl.org/160-meter"])
def test_safe_url_accepts(url: str) -> None:
    assert safe_url(url) == url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://bfra.bg/", "https://bfra.bg/"),
        ("  https://bfra.bg/x?a=1  ", "https://bfra.bg/x?a=1"),
        ("HTTPS://bfra.bg/", "HTTPS://bfra.bg/"),
        ("http://bfra.bg/", None),
        ("javascript:alert(1)", None),
        ("https://", None),
        ("https://bfra.bg/a b", None),
        ("mailto:a@b.bg", None),
        ("", None),
        (None, None),
    ],
)
def test_https_url_accepts_only_https(url: str | None, expected: str | None) -> None:
    assert https_url(url) == expected

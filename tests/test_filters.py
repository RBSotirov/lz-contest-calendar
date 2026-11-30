from datetime import timedelta

import pytest

from lzcc.filters import (
    build_filter_config,
    cheap_filter,
    detail_filter,
    normalise_bands,
    normalise_modes,
)
from lzcc.parse import Details, Listed, Window

from conftest import FIXTURE_NOW as NOW


def cfg(**over):
    args = dict(
        days_ahead=35,
        modes_include=["CW", "FT8", "FT4", "DIGITAL", "RTTY"],
        bands_include=["160m", "80m", "40m", "20m", "15m", "10m", "6m", "2m"],
        exclude_patterns=["QSO Party", "^NCCC ", "Sprint$"],
        always_patterns=["^LZ ", "Balkan"],
        tags=[],
    )
    args.update(over)
    return build_filter_config(**args)


def win(start_h: float, hours: float = 24) -> Window:
    start = NOW + timedelta(hours=start_h)
    return Window(start, start + timedelta(hours=hours))


def listed(name: str = "Some Contest", *windows: Window, id: str = "1") -> Listed:
    return Listed(id, name, windows or (win(1),))


def det(modes: str | None = "CW", bands: str | None = "40m") -> Details:
    return Details(modes_raw=modes, bands_raw=bands)


# --- normalisation ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("FT8/4", {"FT8", "FT4"}),
        ("FT8/FT4", {"FT8", "FT4"}),
        ("ft8/4", {"FT8", "FT4"}),
        ("Digi", {"DIGITAL"}),
        ("Digital", {"DIGITAL"}),
        ("dig", {"DIGITAL"}),
        ("Phone", {"SSB"}),
        ("CW, Phone, Digital", {"CW", "SSB", "DIGITAL"}),
        ("CW/SSB; RTTY + psk", {"CW", "SSB", "RTTY", "PSK"}),
        ("CW, SSB, FM, Digital", {"CW", "SSB", "FM", "DIGITAL"}),
        ("CW Olivia", {"CW", "OLIVIA"}),
        (None, None),
        ("", None),
        ("   ", None),
        ("Olivia", None),
        ("(see rules)", None),
    ],
)
def test_normalise_modes(raw, expected):
    assert normalise_modes(raw) == (frozenset(expected) if expected is not None else None)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("40m Only", {"40m"}),
        ("160m Only", {"160m"}),
        ("160-Meter", {"160m"}),
        ("40", {"40m"}),
        ("20m", {"20m"}),
        ("160, 80, 40, 20, 15, 10m", {"160m", "80m", "40m", "20m", "15m", "10m"}),
        ("HF", {"160m", "80m", "40m", "20m", "15m", "10m"}),
        ("hf", {"160m", "80m", "40m", "20m", "15m", "10m"}),
        ("Low Band", {"160m", "80m", "40m"}),
        ("VHF", {"6m", "2m"}),
        ("UHF", {"70cm"}),
        ("70cm", {"70cm"}),
        ("80m, VHF", {"80m", "6m", "2m"}),
        (None, None),
        ("", None),
        ("50-1296 MHz", None),
        ("see rules", None),
    ],
)
def test_normalise_bands(raw, expected):
    assert normalise_bands(raw) == (frozenset(expected) if expected is not None else None)


# --- stage 1 ----------------------------------------------------------------------------------


def test_cheap_time_window_boundaries():
    c = cfg()
    ended = listed("Ended", Window(NOW - timedelta(hours=5), NOW - timedelta(hours=1)))
    ends_now = listed("EndsNow", Window(NOW - timedelta(hours=5), NOW))
    running = listed("Running", Window(NOW - timedelta(hours=1), NOW + timedelta(hours=1)))
    too_far = listed("TooFar", Window(NOW + timedelta(days=35, seconds=1), NOW + timedelta(days=36)))
    at_horizon = listed("AtHorizon", Window(NOW + timedelta(days=35), NOW + timedelta(days=36)))
    inside = listed("Inside", win(24 * 10))
    kept = cheap_filter([ended, ends_now, running, too_far, at_horizon, inside], c, NOW)
    assert [k.name for k in kept] == ["Running", "AtHorizon", "Inside"]


def test_cheap_keeps_only_kept_windows():
    c = cfg()
    past, soon, far = win(-48, 24), win(5), win(24 * 40)
    [out] = cheap_filter([listed("Multi", past, soon, far)], c, NOW)
    assert out.windows == (soon,)
    assert (out.id, out.name) == ("1", "Multi")


def test_cheap_contest_without_kept_windows_dropped():
    assert cheap_filter([listed("Multi", win(-48, 24), win(24 * 40))], cfg(), NOW) == []


def test_cheap_exclude_pattern_drops():
    items = [listed("CA QSO Party"), listed("NCCC Sprint"), listed("ARRL DX"), listed("Not NCCC x")]
    assert [k.name for k in cheap_filter(items, cfg(), NOW)] == ["ARRL DX", "Not NCCC x"]


def test_patterns_are_case_sensitive_unless_flagged():
    c = cfg(exclude_patterns=["qso party"])
    assert len(cheap_filter([listed("CA QSO Party")], c, NOW)) == 1
    c = cfg(exclude_patterns=["(?i)qso party"])
    assert cheap_filter([listed("CA QSO Party")], c, NOW) == []


def test_always_overrides_exclude_but_not_time_window():
    c = cfg(exclude_patterns=["QSO Party"], always_patterns=["Balkan"])
    inside = listed("Balkan QSO Party")
    ended = listed("Balkan QSO Party", Window(NOW - timedelta(hours=3), NOW - timedelta(hours=1)))
    far = listed("Balkan QSO Party", win(24 * 40))
    assert cheap_filter([inside, ended, far], c, NOW) == [inside]


# --- stage 2 ----------------------------------------------------------------------------------


def test_detail_include_on_match():
    c = detail_filter(listed(), det("CW, SSB", "160, 80, 40m"), cfg())
    assert c is not None
    assert c.modes == {"CW", "SSB"}
    assert c.bands == {"160m", "80m", "40m"}
    assert c.needs_review is False
    assert (c.id, c.name, c.windows) == ("1", "Some Contest", listed().windows)
    assert c.details == det("CW, SSB", "160, 80, 40m")


def test_detail_exclude_on_mode_mismatch():
    assert detail_filter(listed(), det("SSB", "40m"), cfg()) is None


def test_detail_exclude_on_band_mismatch():
    assert detail_filter(listed(), det("CW", "UHF"), cfg()) is None


@pytest.mark.parametrize(
    "modes, bands",
    [("SSB", None), ("SSB", "(see rules)"), ("SSB, Fancy", "40m"), (None, "UHF"), ("SSB", "UHF, mystery")],
)
def test_detail_partly_unknown_fields_are_included_for_review(modes, bands):
    c = detail_filter(listed(), det(modes, bands), cfg())
    assert c is not None and c.needs_review is True


def test_detail_partly_recognised_mode_is_not_dropped():
    c = detail_filter(listed(), det("SSB, PSK31", "40m"), cfg(modes_include=["PSK"]))
    assert c is not None and c.modes == {"SSB", "PSK"} and c.needs_review is False


def test_huge_band_number_is_unrecognised_not_an_error():
    c = detail_filter(listed(), det("CW", "9" * 5000), cfg())
    assert c is not None and c.needs_review is True and c.bands == frozenset()


def test_detail_config_aliases_work():
    c = cfg(modes_include=["Digi"], bands_include=["HF"])
    assert detail_filter(listed(), det("Digital", "20m"), c) is not None


def test_always_overrides_stage2_mismatch():
    c = detail_filter(listed("LZ DX Contest"), det("SSB", "UHF"), cfg())
    assert c is not None
    assert c.needs_review is False
    assert c.modes == {"SSB"}


def test_needs_review_when_details_missing():
    c = detail_filter(listed(), None, cfg())
    assert c is not None
    assert c.needs_review is True
    assert c.details is None
    assert (c.modes, c.bands) == (frozenset(), frozenset())


def test_needs_review_for_always_match_with_missing_details():
    c = detail_filter(listed("LZ Open"), None, cfg())
    assert c is not None and c.needs_review is True


def test_needs_review_unparseable_mode():
    c = detail_filter(listed(), det("(see rules)", "40m"), cfg())
    assert c is not None and c.needs_review is True
    assert c.bands == {"40m"} and c.modes == frozenset()


def test_needs_review_unparseable_band():
    c = detail_filter(listed(), det("CW", "50-1296 MHz"), cfg())
    assert c is not None and c.needs_review is True
    assert c.modes == {"CW"} and c.bands == frozenset()


def test_needs_review_missing_field():
    c = detail_filter(listed(), det(None, "40m"), cfg())
    assert c is not None and c.needs_review is True


def test_partially_unknown_mode_keeps_recognised_only():
    c = detail_filter(listed(), det("CW, Olivia", "40m"), cfg())
    assert c is not None
    assert c.modes == {"CW"}
    assert c.needs_review is True


def test_partially_unknown_band_flags_review():
    c = detail_filter(listed(), det("CW", "40m, 50-1296 MHz"), cfg())
    assert c is not None
    assert c.bands == {"40m"}
    assert c.needs_review is True


# --- tags -------------------------------------------------------------------------------------


TAGS = [
    {"match": "^LZ ", "label": "LZ"},
    {"match": "SST|Slow Speed", "label": "qrp-friendly"},
    {"match": "Open", "label": "LZ"},
]


def test_tags_in_config_order_deduplicated():
    c = detail_filter(listed("LZ Open SST"), det(), cfg(tags=TAGS))
    assert c is not None
    assert c.tags == ("LZ", "qrp-friendly")


def test_tags_follow_config_order_not_match_position():
    c = detail_filter(listed("Slow Speed LZ Open"), det(), cfg(tags=list(reversed(TAGS))))
    assert c is not None
    assert c.tags == ("LZ", "qrp-friendly")


def test_no_tags_when_none_match():
    c = detail_filter(listed("ARRL DX"), det(), cfg(tags=TAGS))
    assert c is not None and c.tags == ()


# --- config errors ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field, value",
    [
        ("exclude_patterns", ["ok", "(unclosed"]),
        ("always_patterns", ["[bad"]),
        ("tags", [{"match": "*oops", "label": "x"}]),
    ],
)
def test_invalid_regex_raises_clear_error(field, value):
    with pytest.raises(ValueError) as err:
        cfg(**{field: value})
    bad = value[-1]["match"] if field == "tags" else value[-1]
    assert bad in str(err.value)


def test_tag_without_label_is_clear_error():
    with pytest.raises(ValueError, match="label"):
        cfg(tags=[{"match": "x"}])

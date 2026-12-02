import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import FIXTURES_DIR
from lzcc.extra import DEFAULT_PATH, load_extra_contests, name_key

NOW = datetime(2026, 1, 20, 12, 0, tzinfo=UTC)
SAMPLE = FIXTURES_DIR / "extra_contests_sample.yaml"

GOOD = """
- name: Good One
  organizer: Club
  start: "2026-03-01T10:00+02:00"
  end: "2026-03-01T12:00+02:00"
  source_url: https://example.org/a
"""


def load(tmp_path: Path, text: str, now: datetime = NOW):
    path = tmp_path / "extra.yaml"
    path.write_text(text, encoding="utf-8")
    return load_extra_contests(path, now)


def entry(**overrides: object) -> str:
    """One YAML entry; a value of ``None`` drops the key."""
    fields: dict[str, object] = {
        "name": "Bad One",
        "organizer": "Club",
        "start": '"2026-03-02T10:00+02:00"',
        "end": '"2026-03-02T12:00+02:00"',
        "source_url": "https://example.org/b",
    }
    fields.update(overrides)
    return "\n".join(f"{'-' if i == 0 else ' '} {k}: {v}" for i, (k, v) in enumerate(_present(fields))) + "\n"


def _present(fields: dict[str, object]) -> list[tuple[str, object]]:
    return [(k, v) for k, v in fields.items() if v is not None]


def test_sample_file_loads_the_three_seed_entries() -> None:
    result = load_extra_contests(SAMPLE, NOW)
    assert result.warnings == []
    milara, levski, balkan = result.contests
    assert milara.name == "Milara Contest"
    assert milara.organizer == "Radio Club Milara Plovdiv (LZ1KFM/LZ5R)"
    assert milara.windows[0].start == datetime(2026, 1, 31, 13, 30, tzinfo=UTC)
    assert milara.windows[0].end == datetime(2026, 1, 31, 16, 30, tzinfo=UTC)
    assert milara.bands == {"80m"}
    assert milara.modes == {"CW", "SSB"}
    assert milara.log_deadline_hours == 48
    assert milara.source_url == "https://bfra.bg/node/115"
    assert milara.details is not None and milara.details.rules_url is None
    assert milara.is_extra and not milara.needs_review
    assert levski.log_deadline_hours == 168
    assert levski.windows[0].end == datetime(2026, 2, 8, 16, 59, tzinfo=UTC)
    assert balkan.windows[0].start == datetime(2026, 2, 15, 13, 0, tzinfo=UTC)
    assert balkan.bands == {"80m", "40m"}
    assert balkan.modes == frozenset()
    assert balkan.needs_review
    assert balkan.log_deadline_hours is None


def test_ids_are_stable_unique_and_never_numeric() -> None:
    first = load_extra_contests(SAMPLE, NOW).contests
    second = load_extra_contests(SAMPLE, NOW + timedelta(days=1)).contests
    assert [c.id for c in first] == [c.id for c in second]
    assert len({c.id for c in first}) == 3
    assert all(c.id.startswith("extra-") and not c.id.isdigit() for c in first)


def test_missing_file_is_empty_and_silent(tmp_path: Path) -> None:
    result = load_extra_contests(tmp_path / "nope.yaml", NOW)
    assert result.contests == [] and result.warnings == []


@pytest.mark.parametrize("text", ["", "# only comments\n# - name: x\n"])
def test_empty_and_comment_only_files_are_valid(tmp_path: Path, text: str) -> None:
    result = load(tmp_path, text)
    assert result.contests == [] and result.warnings == []


@pytest.mark.parametrize("text", ["key: [unclosed", "name: not a list\n", "- [a, b]\n"])
def test_unusable_file_content_never_raises(tmp_path: Path, text: str) -> None:
    result = load(tmp_path, text)
    assert result.contests == []
    assert len(result.warnings) == 1


def test_non_utf8_file_never_raises(tmp_path: Path) -> None:
    path = tmp_path / "extra.yaml"
    path.write_bytes(b"\xff\xfe\x00bad")
    result = load_extra_contests(path, NOW)
    assert result.contests == [] and len(result.warnings) == 1


BAD_ENTRIES = {
    "missing name": entry(name=None),
    "missing organizer": entry(organizer=None),
    "missing start": entry(start=None),
    "missing end": entry(end=None),
    "missing source_url": entry(source_url=None),
    "naive datetime": entry(start="2026-03-02T10:00:00"),
    "date only": entry(start="2026-03-02"),
    "string without offset": entry(start='"2026-03-02T10:00"'),
    "not a timestamp": entry(start='"soon"'),
    "end before start": entry(end='"2026-03-02T09:00+02:00"'),
    "end equals start": entry(end='"2026-03-02T10:00+02:00"'),
    "unknown mode": entry(modes="[CW, MORSE]"),
    "unknown band": entry(bands="[80m, 99m]"),
    "band group": entry(bands="[HF]"),
    "modes not a list": entry(modes="CW"),
    "http source": entry(source_url="http://example.org/b"),
    "javascript rules": entry(rules_url='"javascript:alert(1)"'),
    "source with space": entry(source_url='"https://example.org/a b"'),
    "bad log deadline": entry(log_deadline="soon"),
    "numeric log deadline": entry(log_deadline="48"),
    "long notes": entry(notes="x" * 501),
    "notes not a string": entry(notes="[a]"),
    "year out of range": entry(start='"0001-01-01T00:30+02:00"'),
    "too far ahead": entry(start='"2027-03-02T10:00+02:00"', end='"2027-03-02T12:00+02:00"'),
}


@pytest.mark.parametrize("bad", BAD_ENTRIES.values(), ids=BAD_ENTRIES.keys())
def test_bad_entry_is_skipped_with_one_warning_and_others_load(tmp_path: Path, bad: str, caplog) -> None:
    with caplog.at_level(logging.WARNING):
        result = load(tmp_path, GOOD + bad)
    assert [c.name for c in result.contests] == ["Good One"]
    assert len(result.warnings) == 1
    assert "Bad One" in result.warnings[0] or "entry 2" in result.warnings[0]
    assert result.warnings[0] in caplog.text


def test_unknown_key_warns_but_the_entry_loads(tmp_path: Path) -> None:
    result = load(tmp_path, entry(organiser="typo"))
    assert [c.name for c in result.contests] == ["Bad One"]
    assert len(result.warnings) == 1 and "organiser" in result.warnings[0]


def test_entry_without_name_is_named_by_position(tmp_path: Path) -> None:
    result = load(tmp_path, GOOD + entry(name=None))
    assert "entry 2" in result.warnings[0]


def test_duplicate_entries_load_once(tmp_path: Path) -> None:
    result = load(tmp_path, GOOD + GOOD)
    assert len(result.contests) == 1
    assert len(result.warnings) == 1


def test_ended_entry_is_skipped_silently(tmp_path: Path) -> None:
    result = load(tmp_path, GOOD, now=datetime(2026, 3, 1, 10, 0, tzinfo=UTC))
    assert result.contests == [] and result.warnings == []
    assert result.ended == 1


def test_running_entry_is_kept(tmp_path: Path) -> None:
    result = load(tmp_path, GOOD, now=datetime(2026, 3, 1, 8, 30, tzinfo=UTC))
    assert len(result.contests) == 1


@pytest.mark.parametrize(("days", "accepted"), [(399, True), (401, False)])
def test_400_day_horizon(tmp_path: Path, days: int, accepted: bool) -> None:
    start = NOW + timedelta(days=days)
    text = entry(start=f'"{start:%Y-%m-%dT%H:%M}+00:00"', end=f'"{start + timedelta(hours=2):%Y-%m-%dT%H:%M}+00:00"')
    result = load(tmp_path, text)
    assert bool(result.contests) is accepted
    assert bool(result.warnings) is not accepted


def test_yaml_timestamp_forms_are_both_accepted(tmp_path: Path) -> None:
    """PyYAML loads ``15:30+02:00`` as a str but ``15:30:00+02:00`` as an aware datetime."""
    text = entry(name="Short", start="2026-03-02T10:00+02:00", end="2026-03-02T12:00+02:00")
    text += entry(name="Long", start="2026-03-02T10:00:00+02:00", end="2026-03-02T12:00:00+02:00")
    result = load(tmp_path, text)
    assert result.warnings == []
    short, long = result.contests
    assert short.windows == long.windows
    assert short.windows[0].start == datetime(2026, 3, 2, 8, 0, tzinfo=UTC)


def test_modes_and_bands_are_canonicalised(tmp_path: Path) -> None:
    result = load(tmp_path, entry(modes="[cw, Digi]", bands="[80M, 70cm]"))
    assert result.warnings == []
    assert result.contests[0].modes == {"CW", "DIGITAL"}
    assert result.contests[0].bands == {"80m", "70cm"}


def test_name_key_ignores_case_and_punctuation() -> None:
    assert name_key("Milara Contest") == name_key("MILARA  contest!")
    assert name_key("Vasil Levski HF-Championship") == name_key("vasil levski hf championship")
    assert name_key("Milara Contest") != name_key("Milara Contest 2")


def test_shipped_data_file_is_valid_and_has_no_ended_entry() -> None:
    """Runs against the real clock: an entry that has ended must be removed from the file."""
    now = datetime.now(UTC)
    result = load_extra_contests(DEFAULT_PATH, now)
    assert DEFAULT_PATH.is_file()
    assert result.warnings == []
    assert result.ended == 0

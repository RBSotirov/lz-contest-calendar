import re
from pathlib import Path

import pytest

from lzcc.filters import KNOWN_MODES
from lzcc.render import LEGEND, MODE_GROUPS

CSS = (Path(__file__).resolve().parents[1] / "templates" / "app.css").read_text(encoding="utf-8")
GROUPS = sorted(set(MODE_GROUPS.values()))
_HEX = re.compile(r"--(?P<name>[a-z]+-(?:fg|bg)):\s*(?P<hex>#[0-9a-fA-F]{6})\s*;")


def _theme_blocks() -> dict[str, str]:
    """The three custom-property blocks of app.css, keyed by theme."""
    dark_media = CSS.index("@media (prefers-color-scheme: dark)")
    dark_attr = CSS.index(':root[data-theme="dark"]')
    return {
        "light": CSS[CSS.index(":root {") : dark_media],
        "prefers-dark": CSS[dark_media:dark_attr],
        "dark": CSS[dark_attr : CSS.index("* { box-sizing")],
    }


def _luminance(hex_colour: str) -> float:
    def channel(i: int) -> float:
        c = int(hex_colour[1 + 2 * i : 3 + 2 * i], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(0) + 0.7152 * channel(1) + 0.0722 * channel(2)


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_every_known_mode_has_a_group() -> None:
    assert set(MODE_GROUPS) == KNOWN_MODES


def test_digital_modes_share_a_group() -> None:
    assert {MODE_GROUPS[m] for m in ("FT8", "FT4", "DIGITAL", "PSK")} == {"digital"}
    assert len(GROUPS) == 7


def test_legend_covers_every_group() -> None:
    assert {g for g, _ in LEGEND} == set(MODE_GROUPS.values())


@pytest.mark.parametrize("group", GROUPS)
def test_group_has_a_css_rule(group: str) -> None:
    assert re.search(rf"\.mode-{group}\s*[,{{]", CSS)
    assert f"var(--{group}-bg)" in CSS and f"var(--{group}-fg)" in CSS


@pytest.mark.parametrize("theme", ["light", "prefers-dark", "dark"])
@pytest.mark.parametrize("group", GROUPS)
def test_group_colours_meet_wcag_aa(theme: str, group: str) -> None:
    colours = {m["name"]: m["hex"] for m in _HEX.finditer(_theme_blocks()[theme])}
    assert f"{group}-fg" in colours and f"{group}-bg" in colours
    assert _ratio(colours[f"{group}-fg"], colours[f"{group}-bg"]) >= 4.5

import re
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from conftest import FIXTURE_NOW
from lzcc.parse import Contest, Occurrence, Window
from lzcc.render import RenderStatus, render_pages

ROOT = Path(__file__).resolve().parents[1]
CFG = {"timezone": "Europe/Sofia", "title": "Contests"}


def _pages() -> dict[str, str]:
    start = FIXTURE_NOW + timedelta(hours=3)
    window = Window(start, start + timedelta(hours=2))
    contest = Contest("1", "Test Contest", (window,), None, frozenset({"CW"}), frozenset({"40m"}))
    out = render_pages([Occurrence(contest, window)], CFG, FIXTURE_NOW, RenderStatus(last_refresh=FIXTURE_NOW))
    return {k: v.decode("utf-8") for k, v in out.items()}


def _css() -> str:
    return re.sub(r"\s+", " ", (ROOT / "templates" / "app.css").read_text(encoding="utf-8"))


@pytest.mark.parametrize("page", ["index.html", "en/index.html"])
def test_filters_button_is_hidden_until_js_runs(page: str) -> None:
    tag = re.search(r'<button[^>]*id="filters-btn"[^>]*>', _pages()[page])
    assert tag
    assert re.search(r"\bhidden\b", tag.group(0))
    assert 'aria-expanded="false"' in tag.group(0)
    assert 'aria-controls="filter-panel-body"' in tag.group(0)


@pytest.mark.parametrize("page", ["index.html", "en/index.html"])
def test_filters_and_legend_live_in_panel_body(page: str) -> None:
    html = _pages()[page]
    body = re.search(r'<div id="filter-panel-body">(.*?)</ul>\s*</div>', html, re.S)
    assert body
    assert 'id="filters"' in body.group(1)
    assert 'class="legend"' in body.group(1)
    assert html.index('id="filter-panel"') < html.index('id="filters-btn"')


def test_filters_btn_i18n_has_count_placeholder() -> None:
    for lang in ("bg", "en"):
        js = yaml.safe_load((ROOT / "i18n" / f"{lang}.yaml").read_text(encoding="utf-8"))["js"]
        assert js["filters"].strip()
        assert re.findall(r"\{\w+\}", js["filters_btn"]) == ["{n}"]


def test_css_collapses_panel_on_narrow_screens_only() -> None:
    css = _css()
    assert "#filter-panel.js:not(.open) #filter-panel-body { display: none; }" in css
    assert "@media (max-width: 599px)" in css
    assert "@media (min-width: 600px) { #filters-btn { display: none; } }" in css

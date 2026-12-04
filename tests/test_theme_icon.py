import re

import pytest

from conftest import FIXTURE_NOW
from lzcc.render import RenderStatus, render_pages

CFG = {"timezone": "Europe/Sofia", "title": "Contests"}


def _pages() -> dict[str, str]:
    out = render_pages([], CFG, FIXTURE_NOW, RenderStatus(last_refresh=FIXTURE_NOW))
    return {k: v.decode("utf-8") for k, v in out.items()}


def _toggle(html: str) -> re.Match[str]:
    match = re.search(r'<button[^>]*id="theme-toggle"[^>]*>(.*?)</button>', html, re.S)
    assert match
    return match


@pytest.mark.parametrize("page", ["index.html", "en/index.html"])
def test_theme_toggle_uses_svg_icons(page: str) -> None:
    html = _pages()[page]
    assert "&#9680;" not in html
    assert "◐" not in html
    svgs = re.findall(r"<svg\b[^>]*>", _toggle(html).group(1))
    assert len(svgs) == 2
    for svg in svgs:
        assert 'aria-hidden="true"' in svg
        assert 'focusable="false"' in svg


@pytest.mark.parametrize("page", ["index.html", "en/index.html"])
def test_theme_toggle_keeps_accessible_name(page: str) -> None:
    button_tag = re.search(r'<button[^>]*id="theme-toggle"[^>]*>', _pages()[page]).group(0)
    assert re.search(r'aria-label="[^"]+"', button_tag)
    assert re.search(r'title="[^"]+"', button_tag)

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

I18N_DIR = Path(__file__).parent.parent / "i18n"
TEMPLATES_DIR = Path(__file__).parent.parent / "templates"


def load(lang: str) -> dict[str, Any]:
    return yaml.safe_load((I18N_DIR / f"{lang}.yaml").read_text(encoding="utf-8"))


def key_paths(node: Any, prefix: str = "") -> set[str]:
    if isinstance(node, dict):
        paths: set[str] = set()
        for key, value in node.items():
            paths |= key_paths(value, f"{prefix}{key}.")
        return paths
    return {prefix.rstrip(".")}


def leaves(node: Any, prefix: str = "") -> list[tuple[str, Any]]:
    if isinstance(node, dict):
        out: list[tuple[str, Any]] = []
        for key, value in node.items():
            out += leaves(value, f"{prefix}{key}.")
        return out
    return [(prefix.rstrip("."), node)]


def test_same_keys_including_nested() -> None:
    assert key_paths(load("bg")) == key_paths(load("en"))


@pytest.mark.parametrize("lang", ["bg", "en"])
def test_list_lengths_and_lang_code(lang: str) -> None:
    data = load(lang)
    assert data["lang_code"] == lang
    for node in (data, data["js"]):
        assert len(node["weekdays"]) == 7
        assert len(node["months"]) == 12


@pytest.mark.parametrize("lang", ["bg", "en"])
def test_no_empty_values_and_js_subtree(lang: str) -> None:
    data = load(lang)
    assert isinstance(data["js"], dict) and data["js"]
    for path, value in leaves(data):
        if isinstance(value, list):
            assert value and all(isinstance(v, str) and v.strip() for v in value), path
        else:
            assert isinstance(value, str) and value.strip(), path


def test_attribution_url_identical() -> None:
    assert load("bg")["footer"]["attribution_url"] == load("en")["footer"]["attribution_url"]


def test_format_placeholders_match() -> None:
    bg, en = load("bg"), load("en")
    expected = {"js.tz_visitor": {"{zone}"}, "js.tz_site": {"{zone}"}, "js.filters_btn": {"{n}"}}
    for path in ("badge.starts_in", "js.starts_in", "js.day_label", *expected):
        found = []
        for data in (bg, en):
            node: Any = data
            for part in path.split("."):
                node = node[part]
            found.append(set(re.findall(r"\{\w+\}", node)))
        assert found[0] == found[1], path
        if path in expected:
            assert found[0] == expected[path], path


@pytest.mark.parametrize("lang", ["bg", "en"])
def test_local_label_is_zone_neutral(lang: str) -> None:
    assert not re.search(r"Sofia|София", load(lang)["local"])


def test_static_assets_are_self_contained() -> None:
    js = (TEMPLATES_DIR / "app.js").read_text(encoding="utf-8")
    css = (TEMPLATES_DIR / "app.css").read_text(encoding="utf-8")
    for text in (js, css):
        assert "{{" not in text and "{%" not in text
    assert "http://" not in js and "https://" not in js
    assert "eval(" not in js and "innerHTML" not in js
    assert "@import" not in css and "http" not in css

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest

from conftest import FIXTURE_NOW
from lzcc.parse import Contest, Details, Occurrence, Window
from lzcc.render import (
    LEGEND,
    Footer,
    FooterLink,
    RenderStatus,
    gcal_link,
    inline_hashes,
    render_pages,
    render_starting_pages,
)

CFG = {"timezone": "Europe/Sofia", "title": "Контести — LZ3RBS (KN12)"}
STATUS = RenderStatus(last_refresh=FIXTURE_NOW)
NOW = FIXTURE_NOW  # 2026-11-30 12:01:52Z == 14:01 in Sofia


def occ(
    name: str = "Test Contest",
    start: datetime = NOW + timedelta(hours=3),
    hours: float = 2,
    *,
    cid: str = "101",
    details: Details | None = None,
    modes: frozenset[str] = frozenset({"CW"}),
    bands: frozenset[str] = frozenset({"40m"}),
    tags: tuple[str, ...] = (),
    needs_review: bool = False,
) -> Occurrence:
    window = Window(start, start + timedelta(hours=hours))
    contest = Contest(cid, name, (window,), details, modes, bands, tags, needs_review)
    return Occurrence(contest, window)


def pages(occs: list[Occurrence], now: datetime = NOW) -> dict[str, str]:
    out = render_pages(occs, CFG, now, STATUS)
    return {k: v.decode("utf-8") for k, v in out.items()}


def test_both_pages_with_lang() -> None:
    out = pages([occ()])
    assert set(out) == {"index.html", "en/index.html"}
    assert '<html lang="bg" data-site-tz="Europe/Sofia">' in out["index.html"]
    assert '<html lang="en" data-site-tz="Europe/Sofia">' in out["en/index.html"]
    assert "Контести — LZ3RBS (KN12)" in out["en/index.html"]


def test_status_accepts_mapping_and_none() -> None:
    iso = render_pages([occ()], CFG, NOW, {"last_refresh": NOW.isoformat()})["index.html"].decode()
    assert 'datetime="2026-11-30T12:01:52Z"' in iso
    none = render_pages([occ()], CFG, NOW, RenderStatus())["index.html"].decode()
    assert "<time datetime" not in none


def test_title_falls_back_to_i18n() -> None:
    out = render_pages([occ()], {"timezone": "UTC"}, NOW, STATUS)
    assert "Amateur radio contest calendar" in out["en/index.html"].decode()


def test_localized_weekday_and_month_names() -> None:
    # 2026-12-02 is a Wednesday
    out = pages([occ(start=datetime(2026, 12, 2, 10, tzinfo=UTC))])
    assert "сряда, 2 дек" in out["index.html"]
    assert "Wednesday, Dec 2" in out["en/index.html"]


def test_today_and_tomorrow_grouping() -> None:
    later_today = occ("Later Today", NOW + timedelta(hours=3))
    tomorrow = occ("Tomorrow One", NOW + timedelta(hours=20), cid="102")
    out = pages([tomorrow, later_today])["en/index.html"]
    days = re.findall(
        r'<section class="day" data-date="([\d-]+)">\s*<h2 class="day-title">([^<]+)</h2>(.*?)</section>', out, re.S
    )
    assert [(d, t) for d, t, _ in days] == [("2026-11-30", "Today"), ("2026-12-01", "Tomorrow")]
    assert "Later Today" in days[0][2] and "Tomorrow One" in days[1][2]
    assert "Днес" in pages([later_today])["index.html"]


def test_live_contest_sits_under_today() -> None:
    live = occ("Live One", NOW - timedelta(days=1), hours=40)
    out = pages([live])["en/index.html"]
    assert 'data-date="2026-11-30"' in out and "Today" in out
    assert 'data-state="live">live now<' in out


@pytest.mark.parametrize(
    ("delta", "text"),
    [
        (timedelta(minutes=30), "starts in 30 min"),
        (timedelta(hours=5, minutes=10), "starts in 5 h"),
        (timedelta(hours=47), "starts in 47 h"),
        (timedelta(hours=72), "starts in 3 d"),
    ],
)
def test_starts_in_badge_units(delta: timedelta, text: str) -> None:
    out = pages([occ(start=NOW + delta)])["en/index.html"]
    assert f'data-state="soon">{text}<' in out


def test_ended_occurrences_are_dropped() -> None:
    ended = occ("Gone Contest", NOW - timedelta(hours=5), hours=2)
    boundary = occ("Boundary Contest", NOW - timedelta(hours=2), hours=2, cid="103")
    out = pages([ended, boundary, occ("Kept Contest", cid="104")])
    for html in out.values():
        assert "Gone Contest" not in html and "Boundary Contest" not in html
        assert "Kept Contest" in html


def test_no_cards_shows_empty_message() -> None:
    html = pages([])["en/index.html"]
    assert '<div id="empty">No contests match' in html


@pytest.mark.parametrize(
    ("start", "hours", "local", "utc", "duration"),
    [
        # 2027-03-28: Sofia jumps 03:00 -> 04:00 (01:00 UTC); 22:00Z..02:00Z is 00:00..05:00 local
        (
            datetime(2027, 3, 27, 22, tzinfo=UTC),
            4,
            "28 Mar 00:00 – 28 Mar 05:00",
            "27 Mar 22:00 – 28 Mar 02:00",
            "4 h",
        ),
        # 2026-10-25: Sofia falls back 04:00 -> 03:00 (01:00 UTC); 23:00Z..02:00Z is 02:00..04:00 local
        (
            datetime(2026, 10, 24, 23, tzinfo=UTC),
            3,
            "25 Oct 02:00 – 25 Oct 04:00",
            "24 Oct 23:00 – 25 Oct 02:00",
            "3 h",
        ),
    ],
)
def test_sofia_vs_utc_across_dst(start: datetime, hours: int, local: str, utc: str, duration: str) -> None:
    html = pages([occ(start=start, hours=hours)], start - timedelta(days=2))["en/index.html"]
    assert f"<dd>{local}</dd>" in html
    assert f"<dd>{utc}</dd>" in html
    assert f"<dt>Duration</dt><dd>{duration}</dd>" in html


def test_sofia_hours_shift_across_dst() -> None:
    before = occ(start=datetime(2027, 3, 20, 10, tzinfo=UTC), hours=2)  # EET, +2
    after = occ(start=datetime(2027, 4, 3, 10, tzinfo=UTC), hours=2, cid="102")  # EEST, +3
    html = pages([before, after], datetime(2027, 3, 19, tzinfo=UTC))["en/index.html"]
    assert "12:00–14:00 · UTC 10:00–12:00" in html
    assert "13:00–15:00 · UTC 10:00–12:00" in html


def test_duration_over_dst_is_computed_in_utc() -> None:
    start = datetime(2027, 3, 27, 12, tzinfo=UTC)  # Sat noon UTC to Sun noon UTC, 24 h real
    html = pages([occ(start=start, hours=24)], start - timedelta(days=1))["en/index.html"]
    assert "<dt>Duration</dt><dd>24 h</dd>" in html


def test_gcal_link_round_trip() -> None:
    name = "R&D #1 100% Тест Състезание"
    o = occ(
        name,
        datetime(2026, 12, 5, 18, 30, tzinfo=UTC),
        cid="777",
        details=Details(rules_url="https://example.org/rules?a=1&b=2"),
    )
    url = gcal_link(o)
    parts = urlparse(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "calendar.google.com", "/calendar/render")
    q = parse_qs(parts.query)
    assert q["action"] == ["TEMPLATE"]
    assert q["text"] == [name]
    assert q["dates"] == ["20261205T183000Z/20261205T203000Z"]
    assert "https://www.contestcalendar.com/contestdetails.php?ref=777" in q["details"][0]
    assert "https://example.org/rules?a=1&b=2" in q["details"][0]
    assert "+" not in parts.query  # spaces are %20, not '+'


def test_script_in_name_is_escaped() -> None:
    evil = "<script>alert(1)</script>"
    out = pages([occ(evil, details=Details(exchange=evil, sponsor="<b>x</b>"))])
    for html in out.values():
        assert evil not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "<b>x</b>" not in html


def test_unsafe_rules_url_is_not_linked() -> None:
    html = pages([occ(details=Details(rules_url="javascript:alert(1)"))])["en/index.html"]
    assert "javascript:" not in html
    assert "Rules / website" not in html


def test_links_in_expanded_card() -> None:
    o = occ(cid="42", details=Details(rules_url="https://example.org/r", exchange="RST + zone", sponsor="Some Club"))
    html = pages([o])["en/index.html"]
    assert 'href="https://example.org/r" target="_blank" rel="noopener noreferrer">Rules / website<' in html
    assert 'href="https://www.contestcalendar.com/contestdetails.php?ref=42"' in html
    assert "https://calendar.google.com/calendar/render?action=TEMPLATE&amp;text=" in html
    assert "<dd>RST + zone</dd>" in html and "<dd>Some Club</dd>" in html
    assert html.count('rel="noopener noreferrer"') >= 4


def test_name_is_not_a_link_and_cards_are_details() -> None:
    html = pages([occ("Plain Name")])["en/index.html"]
    assert '<details class="card"' in html and "<summary>" in html
    assert re.search(r"<a [^>]*>\s*Plain Name", html) is None


def test_data_attributes_for_js_contract() -> None:
    start = datetime(2026, 12, 1, 10, tzinfo=UTC)
    o = occ(start=start, modes=frozenset({"SSB", "CW"}), bands=frozenset({"20m", "160m", "40m"}))
    html = pages([o])["en/index.html"]
    assert f'data-start="{int(start.timestamp())}" data-end="{int(start.timestamp()) + 7200}"' in html
    assert 'data-mode="CW SSB"' in html
    assert 'data-band="160m 40m 20m"' in html
    assert '<button type="button" class="chip" data-filter="mode" data-value="CW" aria-pressed="false">' in html
    assert 'data-filter="band" data-value="160m"' in html
    assert '<div id="filters" hidden>' in html and 'id="q"' in html and 'id="clear"' in html
    assert 'id="theme-toggle"' in html
    assert 'data-contest="101"' in html
    assert '<li class="slot" data-start=' in html
    assert '<html lang="en" data-site-tz="Europe/Sofia">' in html


def test_site_tz_comes_from_config_and_tz_note_is_hidden() -> None:
    out = render_pages([occ()], {**CFG, "timezone": "America/Los_Angeles"}, NOW, STATUS)
    for html in (v.decode("utf-8") for v in out.values()):
        assert 'data-site-tz="America/Los_Angeles"' in html
        assert '<html lang="' in html and 'data-site-tz="Europe/Sofia"' not in html
        assert re.search(r'<div id="tz-note"[^>]*\shidden[\s>]', html)
        assert 'id="tz-text"' in html and 'id="tz-toggle"' in html


def test_mode_chips_and_tags_and_review_marker() -> None:
    plain = pages([occ(tags=("LZ", "qrp-friendly"), modes=frozenset({"RTTY"}))])
    assert '<span class="mode mode-rtty" data-mode="RTTY">RTTY</span>' in plain["en/index.html"]
    assert '<span class="tag">LZ</span>' in plain["en/index.html"]
    assert "Incomplete data" not in plain["en/index.html"]
    flagged = pages([occ(needs_review=True)])
    assert '<span class="review">Incomplete data — please check</span>' in flagged["en/index.html"]
    assert "Непълни данни — провери" in flagged["index.html"]


def test_ft8_chip_carries_the_digital_group_class() -> None:
    html = pages([occ(modes=frozenset({"FT8"}))])["en/index.html"]
    assert '<span class="mode mode-digital" data-mode="FT8">FT8</span>' in html
    assert 'data-mode="FT8"' in html.split('class="card"')[1]


def _legend_groups(html: str) -> list[str]:
    legend = re.search(r'<ul class="legend".*?</ul>', html, re.DOTALL)
    return re.findall(r'<li class="mode-(\w+)">', legend.group(0)) if legend else []


@pytest.mark.parametrize("page", ["index.html", "en/index.html"])
def test_legend_lists_only_the_modes_on_the_page(page: str) -> None:
    occs = [
        occ("A", cid="1", modes=frozenset({"CW"})),
        occ("B", cid="2", modes=frozenset({"FT8", "PSK"})),
        occ("C", cid="3", modes=frozenset({"SSTV"})),
        # an ended contest is not on the page, so its mode is not in the legend
        occ("D", NOW - timedelta(hours=5), 2, cid="4", modes=frozenset({"RTTY"})),
    ]
    assert _legend_groups(pages(occs)[page]) == ["cw", "digital", "sstv"]
    every = ("CW", "SSB", "AM", "FM", "FT8", "RTTY", "SSTV")
    all_modes = [occ(m, cid=m, modes=frozenset({m})) for m in every]
    assert [g for g, _ in LEGEND] == _legend_groups(pages(all_modes)[page])


def test_legend_is_left_out_without_known_modes() -> None:
    assert 'class="legend"' not in pages([])["en/index.html"]
    assert 'class="legend"' not in pages([occ(modes=frozenset())])["en/index.html"]
    assert 'class="legend"' not in pages([occ(modes=frozenset({"OTHER"}))])["en/index.html"]


def test_favicon_and_robots_are_linked_from_every_page() -> None:
    first_start = render_starting_pages()
    for html in [*pages([occ()]).values(), *(p.decode("utf-8") for p in first_start.values())]:
        assert '<link rel="icon" href="/favicon.svg" type="image/svg+xml">' in html
        assert '<link rel="icon" href="/favicon.ico" sizes="32x32">' in html


def test_language_switch_links() -> None:
    html = pages([occ()])["index.html"]
    assert re.search(r'<a data-lang="bg"[^>]*href="/"[^>]*aria-current="true">BG</a>', html)
    assert re.search(r'<a data-lang="en"[^>]*href="/en/"[^>]*>EN</a>', html)


def test_i18n_json_block_is_safe_and_complete() -> None:
    import json

    out = render_pages([occ()], CFG, NOW, STATUS)["en/index.html"].decode()
    m = re.search(r'<script type="application/json" id="i18n">(.*?)</script>', out, re.S)
    assert m
    assert "<" not in m.group(1) and ">" not in m.group(1)
    data = json.loads(m.group(1))
    assert data["starts_in"] == "starts in {n} {unit}"
    assert len(data["weekdays"]) == 7


def test_attribution_on_both_pages() -> None:
    out = pages([occ()])
    assert "Данни: WA7BNM Contest Calendar" in out["index.html"]
    assert "Data: WA7BNM Contest Calendar" in out["en/index.html"]
    for html in out.values():
        assert 'href="https://www.contestcalendar.com/"' in html


def _tags(html: str) -> list[str]:
    stripped = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "<\\1></\\1>", html, flags=re.S)
    return re.findall(r"<[a-zA-Z][^>]*>", stripped)


def test_csp_friendly_markup() -> None:
    evil = occ("Name with style=x onclick=y")
    for html in pages([evil, occ(details=Details(rules_url="https://example.org/r"), cid="2")]).values():
        for tag in _tags(html):
            assert not re.search(r"\sstyle\s*=", tag), tag
            assert not re.search(r"\son[a-z]+\s*=", tag), tag
            if tag.startswith("<script"):
                assert "src" not in tag
            if tag.startswith("<link"):
                assert "http" not in tag
        assert "<script src" not in html
        assert not re.search(r'\ssrc\s*=\s*["\']?https?://', html)
        assert not re.search(r'<link[^>]*href\s*=\s*["\']?https?://', html)


def test_inline_bytes_match_hashes() -> None:
    import base64
    import hashlib
    from pathlib import Path

    assets = Path(__file__).parent.parent / "templates"
    script_hash, style_hash = inline_hashes()
    for html_bytes in render_pages([occ()], CFG, NOW, STATUS).values():
        html = html_bytes.decode("utf-8")
        script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
        style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
        assert script.encode() == (assets / "app.js").read_bytes()
        assert style.encode() == (assets / "app.css").read_bytes()
        assert base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() == script_hash
        assert base64.b64encode(hashlib.sha256(style.encode()).digest()).decode() == style_hash


def test_ics_token_never_in_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ICS_TOKEN", "s3cr3t-token-value")
    for html in pages([occ()]).values():
        assert "s3cr3t-token-value" not in html
        assert "ICS_TOKEN" not in html


def test_asset_dirs_exist_beside_the_imported_package() -> None:
    # The wheel carries no templates/i18n: the app must run from the source tree (see Dockerfile).
    from lzcc import render

    assert (render.TEMPLATES_DIR / "page.html.j2").is_file()
    assert (render.I18N_DIR / "bg.yaml").is_file() and (render.I18N_DIR / "en.yaml").is_file()


def test_starting_pages_bilingual() -> None:
    out = {k: v.decode("utf-8") for k, v in render_starting_pages().items()}
    assert set(out) == {"index.html", "en/index.html"}
    bg_title, en_title = "Първото обновяване е в ход", "First refresh in progress"
    bg, en = out["index.html"], out["en/index.html"]
    assert '<html lang="bg">' in bg and '<html lang="en">' in en
    for html in (bg, en):
        assert bg_title in html and en_title in html
        assert 'http-equiv="refresh" content="60"' in html
        assert 'href="https://www.contestcalendar.com/"' in html
        assert "<script" not in html
    assert bg.index(bg_title) < bg.index(en_title)
    assert en.index(en_title) < en.index(bg_title)
    assert "Данни: WA7BNM Contest Calendar" in bg
    assert "Data: WA7BNM Contest Calendar" in en


def test_starting_page_style_matches_csp_hash() -> None:
    import base64
    import hashlib

    for html_bytes in render_starting_pages().values():
        html = html_bytes.decode("utf-8")
        styles = re.findall(r"<style>(.*?)</style>", html, re.S)
        assert len(styles) == 1
        digest = base64.b64encode(hashlib.sha256(styles[0].encode()).digest()).decode()
        assert digest == inline_hashes()[1]
        for tag in _tags(html):
            assert not re.search(r"\sstyle\s*=", tag), tag
            assert not re.search(r"\son[a-z]+\s*=", tag), tag


def extra_occ(**overrides: object) -> Occurrence:
    start = NOW + timedelta(hours=3)
    window = Window(start, start + timedelta(hours=3))
    fields: dict = {
        "id": "extra-0123456789ab",
        "name": "Local Contest",
        "windows": (window,),
        "details": Details(rules_url="https://example.org/rules"),
        "modes": frozenset({"CW"}),
        "bands": frozenset({"80m"}),
        "tags": ("LZ",),
        "organizer": "Radio Club <Example>",
        "notes": "Bring a hat & coffee",
        "log_deadline_hours": 168,
        "source_url": "https://bfra.bg/node/115",
        "is_extra": True,
    }
    fields.update(overrides)
    return Occurrence(Contest(**fields), window)


def test_extra_card_shows_organizer_deadline_notes_and_source() -> None:
    out = pages([extra_occ()])
    en, bg = out["en/index.html"], out["index.html"]
    assert "<dt>Organizer</dt><dd>Radio Club &lt;Example&gt;</dd>" in en
    assert "<dt>Log deadline</dt><dd>within 7 d of the end</dd>" in en
    assert "<dt>Notes</dt><dd>Bring a hat &amp; coffee</dd>" in en
    assert 'href="https://bfra.bg/node/115" target="_blank" rel="noopener noreferrer">Source<' in en
    assert 'href="https://example.org/rules"' in en
    assert '<span class="tag">LZ</span>' in en
    assert "contestdetails.php" not in en and "Details on WA7BNM" not in en
    assert "Организира" in bg and "Източник" in bg and "до 7 дни след края" in bg


def test_log_deadline_in_hours_below_three_days() -> None:
    html = pages([extra_occ(log_deadline_hours=48)])["en/index.html"]
    assert "within 48 h of the end" in html


def test_wa7bnm_card_has_no_extra_rows() -> None:
    html = pages([occ()])["en/index.html"]
    for label in ("Organizer", "Log deadline", "Notes", ">Source<"):
        assert label not in html
    assert "Details on WA7BNM" in html


def test_extra_gcal_link_uses_the_source_url() -> None:
    details = parse_qs(urlparse(gcal_link(extra_occ())).query)["details"][0]
    assert details.splitlines()[0] == "https://bfra.bg/node/115"
    assert "contestcalendar.com" not in details


# --- header: links, intro, structure ----------------------------------------------------------

QRZ = ("https://www.qrz.com/db/LZ3RBS", "LZ3RBS")
LINKS = (
    FooterLink("https://bfra.bg/", {"bg": "БФРЛ", "en": "BFRA"}),
    FooterLink("https://vhfcontest.bfra.bg/", {"en": "BFRA <VHF>"}),
)
TWO_SENTENCES = "First sentence here. Second one follows!"


def header_pages(footer: Footer | None = None, cfg: dict[str, object] | None = None) -> dict[str, str]:
    out = render_pages([occ()], cfg or CFG, NOW, STATUS, footer)
    return {k: v.decode("utf-8") for k, v in out.items()}


def header_html(html: str) -> str:
    return html[html.index("<header>") : html.index("</header>")]


def footer_html(html: str) -> str:
    return html[html.index("<footer>") : html.index("</footer>")]


def link_anchors(html: str) -> list[tuple[str, str]]:
    return re.findall(r'<a href="([^"]+)" target="_blank" rel="noopener noreferrer">([^<]+)</a>', html)


def nav_html(html: str) -> str:
    start = html.index('<nav class="header-links"')
    return html[start : html.index("</nav>", start)]


def test_header_links_always_start_with_wa7bnm() -> None:
    for footer in (None, Footer()):
        nav = nav_html(header_html(header_pages(footer)["en/index.html"]))
        assert 'aria-label="Useful links"' in nav
        assert link_anchors(nav) == [("https://www.contestcalendar.com/", "WA7BNM Contest Calendar")]
    bg_nav = nav_html(header_html(header_pages()["index.html"]))
    assert link_anchors(bg_nav) == [("https://www.contestcalendar.com/", "WA7BNM Contest Calendar")]


def test_header_links_in_order_with_labels_and_fallback() -> None:
    out = header_pages(Footer(QRZ, LINKS))
    en, bg = nav_html(header_html(out["en/index.html"])), nav_html(header_html(out["index.html"]))
    assert link_anchors(en) == [
        ("https://www.contestcalendar.com/", "WA7BNM Contest Calendar"),
        ("https://www.qrz.com/db/LZ3RBS", "LZ3RBS on QRZ"),
        ("https://bfra.bg/", "BFRA"),
        ("https://vhfcontest.bfra.bg/", "BFRA &lt;VHF&gt;"),
    ]
    assert [label for _, label in link_anchors(bg)] == [
        "WA7BNM Contest Calendar",
        "LZ3RBS в QRZ",
        "БФРЛ",
        "BFRA &lt;VHF&gt;",  # no bg label: the English one
    ]


def test_header_with_only_qrz() -> None:
    nav = nav_html(header_html(header_pages(Footer(QRZ))["en/index.html"]))
    assert [label for _, label in link_anchors(nav)] == ["WA7BNM Contest Calendar", "LZ3RBS on QRZ"]


def test_footer_keeps_only_the_attribution_link() -> None:
    for footer in (None, Footer(QRZ, LINKS)):
        html = footer_html(header_pages(footer)["en/index.html"])
        assert "<nav" not in html
        assert html.count("<a ") == 1
        assert '<a href="https://www.contestcalendar.com/" rel="noopener noreferrer">' in html
        assert "BFRA" not in html and "QRZ" not in html


def test_header_order_top_row_tz_note_intro_links() -> None:
    cfg = {**CFG, "intro": {"en": TWO_SENTENCES}}
    html = header_html(header_pages(Footer(QRZ, LINKS), cfg)["en/index.html"])
    positions = [
        html.index('<div class="header-top">'),
        html.index('id="tz-note"'),
        html.index('class="intro intro-wide"'),
        html.index('<nav class="header-links"'),
    ]
    assert positions == sorted(positions)
    top = html[positions[0] : positions[1]]
    assert top.index("<h1>") < top.index('class="header-controls"')
    assert top.index('class="header-controls"') < top.index('id="lang-switch"') < top.index('id="theme-toggle"')
    assert top.index("Last refresh") < top.index('class="header-controls"')


def test_tz_note_placeholder_is_hidden_and_empty_of_text() -> None:
    html = header_html(header_pages()["en/index.html"])
    note = re.search(r'<div id="tz-note"[^>]*hidden[^>]*>(.*?)</div>', html, re.S)
    assert note
    assert 'id="tz-text"' in note.group(1) and '<button type="button" id="tz-toggle"' in note.group(1)


def test_no_intro_means_no_intro_element() -> None:
    for cfg in (CFG, {**CFG, "intro": {}}):
        for html in header_pages(None, cfg).values():
            assert 'class="intro' not in html


def test_intro_with_one_sentence_renders_only_the_wide_paragraph() -> None:
    html = header_html(header_pages(None, {**CFG, "intro": {"en": "Just one sentence."}})["en/index.html"])
    assert '<p class="intro intro-wide">Just one sentence.</p>' in html
    assert "intro-narrow" not in html and "<details" not in html


def test_intro_with_two_sentences_adds_the_narrow_details() -> None:
    html = header_html(header_pages(None, {**CFG, "intro": {"en": TWO_SENTENCES}})["en/index.html"])
    assert f'<p class="intro intro-wide has-narrow">{TWO_SENTENCES}</p>' in html
    summary = '<summary>First sentence here. <span class="more">More</span></summary>'
    assert f'<details class="intro intro-narrow">{summary}<p>Second one follows!</p></details>' in html


def test_intro_more_text_is_localized() -> None:
    cfg = {**CFG, "intro": {"en": TWO_SENTENCES}}
    out = header_pages(None, cfg)
    assert '<span class="more">More</span>' in out["en/index.html"]
    assert '<span class="more">Повече</span>' in out["index.html"]


@pytest.mark.parametrize("sentence_end", [".", "!", "?", "…"])
def test_intro_splits_after_any_sentence_end_mark(sentence_end: str) -> None:
    html = header_pages(None, {**CFG, "intro": {"en": f"One{sentence_end} Two"}})["en/index.html"]
    assert f"<summary>One{sentence_end} " in html and "<p>Two</p></details>" in html


def test_intro_is_escaped_in_both_variants() -> None:
    cfg = {**CFG, "intro": {"en": "A <b>bold</b> start. Then <i>more</i> & more."}}
    html = header_html(header_pages(None, cfg)["en/index.html"])
    assert "<b>" not in html and "<i>" not in html
    assert html.count("A &lt;b&gt;bold&lt;/b&gt; start.") == 2
    assert "Then &lt;i&gt;more&lt;/i&gt; &amp; more." in html


def test_intro_uses_the_page_language_and_falls_back_to_english() -> None:
    both = header_pages(None, {**CFG, "intro": {"en": "English text.", "bg": "Български текст."}})
    assert "Български текст." in both["index.html"] and "English text." not in both["index.html"]
    assert "English text." in both["en/index.html"] and "Български" not in both["en/index.html"]
    only_en = header_pages(None, {**CFG, "intro": {"en": "English text."}})
    assert 'class="intro intro-wide">English text.</p>' in only_en["index.html"]

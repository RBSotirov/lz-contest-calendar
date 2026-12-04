# LZ Contest Calendar — specification

A small service that reads the **WA7BNM Contest Calendar** (contestcalendar.com), filters it to the
contests the operator configured in `config.yaml` actually cares about (LZ3RBS, KN12ln, Bulgaria is
the reference deployment; no identity is hard-coded), and publishes:

1. a **private iCal feed** (`.ics`) for personal subscription in Google Calendar, and
2. a **public, modern, bilingual (Bulgarian / English) web page** listing the filtered contests,
   with the attribution WA7BNM requires.

## Data sources

All network data comes from contestcalendar.com. Nothing else is queried. Contests that WA7BNM does
not list come from a curated local file, `data/extra_contests.yaml` (no network, see "Curated local
contests").

| Source | URL | Gives |
|---|---|---|
| 5-week calendar | `https://www.contestcalendar.com/fivewkcal.php` | the list: contest name, UTC date/time window(s), contest ID (from the `+` link) |
| Contest detail page | `https://www.contestcalendar.com/contestdetails.php?ref=<ID>` | mode, bands, exchange, rules/website URL ("Find rules at"), sponsor |
| 8-day calendar | `https://www.contestcalendar.com/weeklycont.php` | details for the next ~8 days in one request (name, time, mode, bands, rules link); used to fill details cheaply before falling back to detail pages |
| RSS | `https://www.contestcalendar.com/calendar.rss` | optional cross-check of the list; not required |
| Curated extras | `data/extra_contests.yaml` (in the repository and the image) | local contests WA7BNM does not list, e.g. BFRA contests; read on every refresh, never fetched |

Notes on the formats (verify against fixtures, do not trust this blindly):

- In the 5-week calendar the contest name is plain text; the link is the `+` before it, pointing to
  `contestdetails.php?ref=<ID>`. Mode and bands are **not** separate fields there; they only appear
  in some names ("(CW)", "160-Meter"), so details come from the detail page or the 8-day page.
- Times look like `0000Z-0100Z, Monday ( Nov 30)` or `2200Z, Dec 4 to 1600Z, Dec 6`. A contest can
  have several windows (e.g. CW and SSB parts); keep each window as its own occurrence.
- The 8-day page links contests by `#<ID>` anchors; use the same ID to join with the 5-week list.

### Terms of use (hard requirements)

WA7BNM Terms of Use: https://contestcalendar.com/terms.php

- The ICS output is **personal use only**. Serve it on an unguessable path (a random token from
  the environment) and never link it from the public page.
- The public page must be labelled **"WA7BNM Contest Calendar"** and link to
  https://www.contestcalendar.com/ and to each contest's details.

### Be polite to the source

- List refresh (5-week + 8-day): at most once every 6 hours (configurable, minimum 3 h).
- Detail pages: fetched only for contests that passed the name/time filters; cached on disk for
  **7 days** per ID; at most **1 request every 2 seconds**; at most 100 detail requests per refresh.
- `User-Agent: lz-contest-calendar/<version> (<operator.callsign>; +<operator.contact_url>)`, with
  both values taken from `config.yaml`. The service refuses to start without them.
- `If-Modified-Since` / `ETag` when the server provides them.
- Raw responses cached on disk; on fetch errors, fall back to the cache and report it in `status.json`.

## Filtering (`config.yaml`)

All filters come from `config.yaml` (see `config.example.yaml`). The `operator` section identifies
who runs the service (used in the User-Agent); both keys are required:

- `operator.callsign`: stripped and upper-cased; must match `[A-Z0-9]+(/[A-Z0-9]+)*`; 3–20
  characters.
- `operator.contact_url`: stripped; must start with `https://` or `http://` (with a host) or
  `mailto:` (with a non-empty part on each side of `@`); ASCII only (punycode an IDN); no
  whitespace, control characters, `(` or `)`.

Two filter stages:

1. **Cheap filters, before any detail request:** time window (`window.days_ahead`, not ended yet)
   and `exclude.name_patterns`. `include.always` overrides the exclusion (not the time window).
2. **Detail filters, after details are known:** mode list intersects `modes.include`
   (case-insensitive; normalise `FT8/4` → `FT8`, `FT4`; `Digital`/`Digi`/`Dig` → `DIGITAL`;
   `Phone` → `SSB`) **and** bands intersect `bands.include` (normalise `40m Only` → `40m`,
   `160-Meter` → `160m`; a bare number means metres; `HF` / `Low Band` expand to their bands).
   `include.always` overrides this stage too.

### Curated local contests (`data/extra_contests.yaml`)

A YAML list, read on every refresh (module `extra.py`); an empty or comment-only file is valid and
ships that way: **only contests with confirmed future dates, each with the `source_url` that confirms
the date, never placeholders or past-year entries** (test data lives in
`tests/fixtures/extra_contests_sample.yaml`).

- Required: `name`, `organizer`, `start`, `end` (ISO 8601 **with** a UTC offset, e.g.
  `2027-01-30T15:30+02:00`; `end` after `start`; a date, a value without offset or a non-ISO string is
  rejected), `source_url` (https). Optional: `modes`, `bands` (canonical values only: modes from the
  known list, bands such as `80m`/`70cm`, no groups like `HF`), `rules_url` (https), `log_deadline`
  (`48h` or `7d`, counted from the contest end, shown on the card), `notes` (at most 500
  characters). An unknown key warns but the entry loads. A missing `modes` or `bands` sets
  `needs_review`; nothing is invented.
- Validation: a broken entry is skipped with a warning in the log and in the `warnings` list of
  `status.json`; it never stops the service and the other entries still load. An entry that has
  already ended is skipped silently; an entry starting more than 400 days ahead is rejected as a
  likely wrong year. A test checks that the shipped file has no entry that has already ended.
- Filtering: extras skip stage 2 (mode/band) but go through stage 1: the time window and
  `exclude.name_patterns`, where `include.always` overrides an exclusion exactly as for WA7BNM
  contests. They get the tag `LZ` plus any matching `tags.manual` label, and show the organizer.
- Deduplication: an extra that matches a WA7BNM occurrence (same start instant, name equal ignoring
  case and punctuation) is dropped and the WA7BNM contest is kept, with the extra's `notes` added. If
  the WA7BNM twin was filtered out, the extra is kept.
- Extras have no WA7BNM ID: their ID is `extra-` plus a hash of the normalised name and start, stable
  across refreshes.

Unknown or unparseable mode/band fields: **include** the contest and mark it `needs_review: true`
(shown with a small marker on the page) rather than silently dropping it.

Power class (QRP/low power) is **not** in the source data. Do not guess it. `tags.manual` in config
attaches labels such as `qrp-friendly` or `LZ` to contest names by regex; they are shown on the page.

## Public web page

### Look and feel

- Modern, clean, card-based layout; system font stack; dark and light themes following
  `prefers-color-scheme`, with a manual toggle. Readable and usable on a phone (single column),
  two or three columns on desktop.
- Grouped by day with sticky day headers ("Днес", "Утре", then weekday + date).
- Each contest card shows: name, time window in the **display time zone** (`display.timezone`,
  default `Europe/Sofia`; primary) and **UTC** (secondary), duration, mode chips, band chips, manual
  tags, and a **status badge**: "в ход" / "live now", "започва след 3 ч" / "starts in 3 h",
  "приключи" is never shown (ended contests are dropped).
- **Session cards**: a contest with several time slots on the same day (in the display time zone)
  is one card listing the slots, not one card per slot. The badge is "live now" while any slot is
  running, otherwise the countdown to the next slot. The duration is shown only when all slots have
  the same length.
- Colour-coded mode chips in groups (CW, SSB, AM, FM, the digital modes FT8/FT4/DIGITAL/PSK sharing
  one colour, RTTY, SSTV) with a legend that lists only the modes of the contests on the page (not
  of the filtered view, so it does not change while filtering; no legend when none is known); colours must keep WCAG AA contrast in both themes and not
  be the only carrier of meaning (chips also have text).

### Interactions (progressive enhancement)

The page is server-rendered static HTML and fully readable without JavaScript. A small inline
vanilla JS (no frameworks, no CDN, no external requests) adds:

- **Filter chips** for mode and band, plus a text search over names; state kept in the URL
  query string (`?mode=CW&band=40m&q=lz`) so a filtered view can be shared.
- **Live status badges** that update every minute from the times embedded in `data-*` attributes.
- **Theme toggle** remembered in `localStorage` (wrapped in try/catch; works without it).
- **Visitor time zone**: by default the times are shown in the visitor's own time zone (UTC stays
  as the secondary time; when the zone shown is UTC the time is shown once, followed by "UTC"). The
  header's "last refresh" time follows the zone shown. A note under the header names the zone in use and has a toggle to switch
  to the site's `display.timezone` and back; the choice is kept in `localStorage` under `lzcc-tz`
  (try/catch). Switching rebuilds the day groups and session cards in the browser. Without
  JavaScript the page keeps the server-rendered times in the display time zone.
- **Mobile filter panel**: below 600 px the filter chips, search and legend sit in a collapsible
  panel opened by a button once the script has run (without JavaScript they stay visible); from
  600 px up they are always visible.

### Bilingual UI (bg / en)

- Two static pages are generated: `/` (Bulgarian, default) and `/en/` (English). Contest names stay
  in English as published. All UI strings come from one translations file (`i18n/bg.yaml`,
  `i18n/en.yaml`); no hard-coded UI text in templates.
- A language switch (`БГ | EN`) in the header links to the same view in the other language,
  keeping the filter query string. The choice is remembered in `localStorage`; the server does not
  redirect on `Accept-Language` (keep it predictable and cache-friendly).
- `<html lang>` set correctly; dates and weekday names formatted per language.

### Contest links

Clicking a card expands it (`<details>`/`<summary>`, so it works without JS) and shows:

- **"Правила / сайт" / "Rules / website"**: the official rules or contest website URL from the
  detail page (opens in a new tab, `rel="noopener noreferrer"`).
- **"Детайли в WA7BNM" / "Details on WA7BNM"**: `contestdetails.php?ref=<ID>` (attribution).
- **"Добави в Google Calendar" / "Add to Google Calendar"**: a per-contest Google Calendar template
  link (`https://calendar.google.com/calendar/render?action=TEMPLATE&text=...&dates=...&details=...`)
  for the visitor's own calendar. This is not the ICS feed.
- Exchange and sponsor, when the detail page has them.
- Curated extras additionally show the organizer, the log deadline ("Log due within 48 h of the end")
  and the notes, and link **"Източник" / "Source"** (`source_url`) instead of the WA7BNM details
  page. Their Google Calendar link and ICS description use `source_url` too.

The contest name itself is not a link (the whole card toggles), to avoid accidental navigation on
phones.

### Footer / header

- Header: title from config, last refresh time, language switch, theme toggle, the visitor
  time-zone note, the optional intro and the header link row.
- Optional intro, `display.intro` with `en` (required when the key is set) and `bg` (optional,
  falls back to `en`); plain text only, rendered escaped. On narrow screens only the first sentence
  is shown, with the rest behind a "More" ("Повече") disclosure. Nothing is shown when it is not configured.
- Header link row, a `<nav>` in the header: "WA7BNM Contest Calendar" (https://www.contestcalendar.com/) first, then
  `operator.qrz_url` as "<callsign> on QRZ" when set, then `display.links[]` (`url` plus
  `label: {bg, en}`) in config order. All URLs must be https (anything else is a config error);
  links open in a new tab with `rel="noopener noreferrer"`. The label for the page language is
  used, with the `en` label (required) as the fallback. The WA7BNM link is always present; the
  others are not hard-coded and are shown only when configured.
- Footer: the visible attribution "Данни: WA7BNM Contest Calendar" / "Data: WA7BNM Contest
  Calendar", linking to https://www.contestcalendar.com/. It stays in the footer as required by
  the WA7BNM Terms of Use.
- No tracking, no analytics, no cookies, no external fonts or scripts.

## Other outputs

Written to `OUTPUT_DIR` (default `/data/public`), atomically (temp file, then rename):

- `index.html`, `en/index.html` (see above).
- `<ICS_TOKEN>/contests.ics`: RFC 5545 calendar, one VEVENT per occurrence, stable `UID`
  (hash of contest ID + start), times in UTC, `SUMMARY` = name (+ mode), `DESCRIPTION` with modes,
  bands, rules URL and the WA7BNM details URL, `URL` = rules URL. For curated extras the
  description has organizer, log deadline, notes and `Source: <source_url>` instead of the WA7BNM
  line, and `URL` falls back to `source_url`.
- `status.json`: last refresh, counts (listed / after cheap filters / details fetched / from cache /
  included / needs_review / extra_loaded / extra_included), `warnings` (skipped extras, at most 20),
  last error if any, and `stale` (the staleness value at write time, see
  `/healthz` below).

## Runtime

- Python 3.12, one process: a loop that refreshes every `refresh_hours` and a small read-only HTTP
  server (stdlib `ThreadingHTTPServer`) on `PORT` (default 8090) serving `OUTPUT_DIR` only.
  No directory listing, no paths outside `OUTPUT_DIR`, `GET`/`HEAD` only, sensible
  `Content-Type`, `Cache-Control: max-age=300` for HTML, and security headers
  (`Content-Security-Policy` allowing only inline script/style of the page itself,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`).
- Site files shipped with the code (not in `OUTPUT_DIR`): `/favicon.svg` (a plain SVG calendar
  icon, linked with `<link rel="icon">`), `/favicon.ico` (a 32 px PNG-in-ICO, so browsers that ask for
  it get `200`) and `/robots.txt` (`Allow: /`). The CSP's `img-src 'self' data:` already covers them.
- First start: until the first successful refresh, `/` and `/en/` answer `503` with
  `Retry-After: 60` and a bilingual "first refresh in progress" page. That page is never cached
  and never written to the output directory. `/en` without a slash redirects to `/en/`.
- `GET /healthz` returns `200` when fresh and `503` when stale or when `status.json` is
  unavailable (missing, unreadable, invalid JSON or not an object). Stale means
  `now − reference > 2 × refresh_hours`, where the reference is `last_success` or, when there is
  none, the process start time. The body is `status.json` with `stale` computed live.
- Configuration: `config.yaml` (mounted read-only) plus environment variables `ICS_TOKEN`
  (required, 32+ characters), `OUTPUT_DIR`, `CACHE_DIR`, `PORT`, `TZ`.
- Dependencies: keep minimal. Allowed: `httpx`, `beautifulsoup4`, `icalendar`, `jinja2`,
  `pyyaml`, `pytest`, and `ruff` (dev-only, lint and format). Anything else needs a reason in the
  PR description. Pins live in `requirements.txt` / `requirements-dev.txt` (hashed, pip-tools
  format). uv and pip-tools are maintainer tools, not dependencies.
- `Dockerfile`: multi-stage (`base`, `test`, `runtime`) on `python:3.12-slim`. The `runtime` image
  has runtime dependencies only, installed from the lock with `--require-hashes`, a non-root user
  (uid 1000), no build tools left in the image, and a `HEALTHCHECK` on `/healthz` that goes
  unhealthy when the service is stale.
- `compose.yml` for the homelab: one service, `restart: unless-stopped`, named volumes for cache
  and output, `config.yaml` bind-mounted read-only, `env_file: .env`, port `8090:8090` published
  on the LAN (it will sit behind Caddy). A second service, `lzcc-test` (profile `test`,
  `network_mode: none`), runs the test stage.
- License: MIT.

## Tests

- `pytest`, offline: parsers are tested against saved fixtures in `tests/fixtures/`
  (one 5-week sample, one 8-day sample, two or three detail pages, trimmed to a few contests).
- Cover: parsing of single and multi-window times, ID joining between pages, mode/band
  normalisation, both filter stages and `include.always`, `needs_review`, the time window,
  UTC → Europe/Sofia conversion (incl. DST change), detail-cache expiry and the request rate limit
  (with a fake clock, no real sleeping), ICS validity (parse it back with `icalendar`), stable
  UIDs, both language pages render with no missing translation keys, the Google Calendar link
  encoding, and the HTTP server refusing path traversal and non-GET methods. Also cover operator
  validation, staleness (`status.json` and `/healthz`), the first-start page and packaging checks.
- CI (`.github/workflows/ci.yml`, on push and pull request, Python 3.12, `permissions: contents:
  read`, every action pinned to a full commit SHA with a version comment) installs
  `requirements-dev.txt` with `--require-hashes` and runs `ruff check .`, `ruff format --check .` and
  `pytest`. The same three must pass locally or in the `test` container.
- Also cover the curated extras (validation, safety checks, filtering, deduplication, rendering, ICS),
  the header links and intro config and rendering, and the workflow and ignore-file checks.
- New in 1.3: `tests/test_sessions.py` (session cards), `tests/test_mode_colours.py` (mode groups
  and legend), `tests/test_theme_icon.py` (theme toggle icon), `tests/test_filter_panel.py` (mobile
  filter panel), and `tests/test_app_js.py` plus `tests/js/app_logic.test.js` (the page script's
  visitor time zone and session grouping logic, run with Node when it is installed).
- Also cover the UTC-once card times, the last-refresh time in the visitor's zone, the
  legend limited to the modes on the page, and the site files (`/favicon.svg`, `/favicon.ico`, `/robots.txt`).

## Out of scope (v1)

Telegram alerts, log deadlines for WA7BNM contests (only curated extras have them), user accounts, a database, languages other than bg/en.

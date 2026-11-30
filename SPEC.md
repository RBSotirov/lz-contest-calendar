# LZ Contest Calendar — specification

A small service that reads the **WA7BNM Contest Calendar** (contestcalendar.com), filters it to the
contests LZ3RBS (KN12ln, Bulgaria) actually cares about, and publishes:

1. a **private iCal feed** (`.ics`) for personal subscription in Google Calendar, and
2. a **public web page** listing the filtered contests, with the attribution WA7BNM requires.

## Data source and terms (hard requirements)

- RSS: `https://www.contestcalendar.com/calendar.rss`
- Details (mode, bands, rules link): the 8-day calendar `https://www.contestcalendar.com/weeklycont.php`
  and, where needed, each contest's detail page linked from it.
- WA7BNM Terms of Use (https://contestcalendar.com/terms.php):
  - The ICS output is **personal use only**. It must be served on an unguessable path
    (a random token from config), never linked from the public page.
  - The public page must be labelled **"WA7BNM Contest Calendar"** and link to
    https://www.contestcalendar.com/ (and each contest's rules/details link).
- Be polite to the source:
  - at most one full refresh every 6 hours (configurable, minimum 3 h);
  - send `User-Agent: lz-contest-calendar/<version> (LZ3RBS; +https://lz3rbs.com)`;
  - use `If-Modified-Since` / `ETag` when the server provides them;
  - cache raw responses on disk and fall back to the cache on fetch errors;
  - never fetch detail pages for contests that the cheap filters already excluded.

## Filtering (`config.yaml`)

All filters come from `config.yaml` (see `config.example.yaml`). A contest is **included** if:

- its mode list intersects `modes.include` (case-insensitive; normalise `FT8/4` → `FT8`, `FT4`;
  `Digital`/`Digi` → `DIGITAL`), **and**
- its bands intersect `bands.include` (normalise `40m Only` → `40m`; a bare number means metres), **and**
- its name does not match any regex in `exclude.name_patterns`, **and**
- it starts within `window.days_ahead` days (and has not ended yet),

or if its name matches any regex in `include.always` (overrides everything except the time window).

Unknown or unparseable mode/band fields: **include** the contest and mark it `needs_review: true`
(shown with a small marker on the page) rather than silently dropping it.

Power class (QRP/low power) is **not** in the source data. Do not guess it. Optional
`tags.manual` in config lets the operator attach labels such as `qrp-friendly` to contest names
by regex; they are shown on the page.

## Output

Written to `OUTPUT_DIR` (default `/data/public`), atomically (write temp file, then rename):

- `index.html`: static page, Bulgarian UI text with English contest names. For each contest:
  name, start–end in **UTC and Europe/Sofia**, modes, bands, manual tags, link to rules.
  Grouped by day. A header "Data: WA7BNM Contest Calendar" with the link. Last refresh time.
  No JavaScript required; minimal inline CSS; dark-mode friendly; readable on a phone.
- `<ICS_TOKEN>/contests.ics`: RFC 5545 calendar, one VEVENT per contest, stable `UID`
  (hash of name + start), times in UTC, `DESCRIPTION` with modes, bands and rules URL.
- `status.json`: last refresh, counts (fetched / included / needs_review), last error if any.

## Runtime

- Python 3.12, one process: a loop that refreshes every `refresh_hours` and a tiny read-only
  HTTP server (stdlib `ThreadingHTTPServer`) on `PORT` (default 8090) serving `OUTPUT_DIR`
  only. No directory listing, no paths outside `OUTPUT_DIR`, `GET`/`HEAD` only.
- `GET /healthz` returns 200 with `status.json`.
- Configuration: `config.yaml` (mounted) plus environment variables `ICS_TOKEN` (required,
  32+ chars), `OUTPUT_DIR`, `CACHE_DIR`, `PORT`, `TZ`.
- Dependencies: keep minimal. Allowed: `httpx`, `beautifulsoup4`, `icalendar`, `jinja2`,
  `pyyaml`, `pytest`. Anything else needs a reason in the PR description.
- `Dockerfile`: `python:3.12-slim`, non-root user (uid 1000), no build tools left in the image.
- `compose.yml` for deployment on the homelab: one service, `restart: unless-stopped`,
  volumes for cache and output, `env_file: .env`, port `127.0.0.1:8090:8090` is **not** required:
  publish `8090:8090` (LAN; it will sit behind Caddy).

## Tests

- `pytest`, offline: parsers are tested against saved fixtures in `tests/fixtures/`
  (one RSS sample and one weeklycont.php sample, trimmed to a few contests).
- Cover: mode/band normalisation, filters and `include.always`, `needs_review`, the time window,
  UTC → Europe/Sofia conversion (incl. DST change), ICS validity (parse it back with `icalendar`),
  stable UIDs, the HTTP server refusing path traversal and non-GET methods.
- CI is not required yet; `pytest` must pass locally in the container.

## Out of scope (v1)

Telegram alerts, contest log deadlines, user accounts, a database.

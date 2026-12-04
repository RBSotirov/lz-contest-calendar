**English** | [Български](README.bg.md)

[![CI](https://github.com/RBSotirov/lz-contest-calendar/actions/workflows/ci.yml/badge.svg)](https://github.com/RBSotirov/lz-contest-calendar/actions/workflows/ci.yml)

# lz-contest-calendar

## 1. What it is and who it is for

A filtered contest calendar for amateur-radio operators. It serves a public bilingual (Bulgarian and
English) page and a private iCal feed that you can subscribe to from your calendar app. Only the
contests that match your modes, bands and name filters are listed.

It was built for LZ3RBS (KN12ln) and runs on a homelab, but any operator can deploy it with their own
`config.yaml`.

- Spec: [SPEC.md](SPEC.md)
- Agent rules: [CLAUDE.md](CLAUDE.md)

## 2. The WA7BNM Contest Calendar

All contest data comes from the [WA7BNM Contest Calendar](https://www.contestcalendar.com/), the
long-running calendar of amateur-radio contests run by Bruce Horn, WA7BNM. This project reads it
politely (a refresh every few hours at most, cached responses, a User-Agent that names you and gives a
contact URL) and attributes it on the public page.

## 3. Quick start for another operator

```
git clone <url-of-this-repository>
cd lz-contest-calendar
cp config.example.yaml config.yaml
echo "ICS_TOKEN=$(openssl rand -hex 24)" > .env
```

Before you start anything, edit `config.yaml`. `config.example.yaml` is an LZ example (it names
LZ3RBS), so adapt it to yourself:

- Set `operator.callsign` and `operator.contact_url`. Both are required; they go into the User-Agent
  sent to contestcalendar.com, so they must identify you, not the reference operator. The contact
  URL must be ASCII (use punycode for an IDN).
- Adapt the filters, `display.title` and the timezone.
- Optionally set `operator.qrz_url` and `display.links` for the header links (https only), and
  `display.intro` for a short text under the title.

Then start the service:

```
docker compose up -d --build
```

1. Open `http://<host>:8090/` for the public page.
2. Subscribe to `http://<host>:8090/<ICS_TOKEN>/contests.ics` in your calendar app (personal use).

`config.yaml` and `.env` are not committed and must never be.

## 4. Configuration reference

### `config.yaml`

| Key | Default | Notes |
| --- | --- | --- |
| `operator.callsign` | none, required | Your callsign; sent in the User-Agent |
| `operator.contact_url` | none, required | A URL where WA7BNM can reach you; sent in the User-Agent |
| `operator.qrz_url` | | Optional https link shown in the header links as `<callsign> on QRZ` |
| `refresh_hours` | `6` | Minimum `3` |
| `window.days_ahead` | `35` | How far ahead contests are listed |
| `modes.include` | see `config.example.yaml` | Contests are kept when their modes intersect this list (case-insensitive) |
| `bands.include` | see `config.example.yaml` | Contests are kept when their bands intersect this list |
| `exclude.name_patterns` | | Regexes; matching contests are dropped before any detail request |
| `include.always` | | Regexes; matching contests bypass the exclusions and the mode/band filters (not the time window) |
| `tags.manual[].match` | | Regex on the contest name |
| `tags.manual[].label` | | Label shown on the page for contests matching `match` |
| `display.timezone` | `Europe/Sofia` | The site's time zone; visitors see their own time zone by default and can switch to this one |
| `display.title` | | Page title |
| `display.intro.en` | | Optional short plain text under the title; required when `display.intro` is set and the fallback when `bg` is missing |
| `display.intro.bg` | | Optional Bulgarian intro text; on narrow screens only the first sentence is shown |
| `display.links[].url` | | Optional header links, shown in order after WA7BNM and QRZ; https only, opened in a new tab |
| `display.links[].label.{bg,en}` | | Link text per language; `en` is required and is the fallback when `bg` is missing |

The optional intro looks like this (the `en` text is required, `bg` falls back to it):

```
display:
  intro:                  # optional short text under the title; plain text only, bg falls back to en
    en: "A calendar of ham radio contests for the next 5 weeks. For all radio amateurs who take part in contests or simply want to know what's on the air. For each contest: start and end times (local and UTC), modes, bands and a link to the rules, plus one-click adding to your calendar. Data comes from the WA7BNM Contest Calendar and is updated automatically, plus local BFRA and club contests."
    bg: "Календар на радиолюбителските контести за следващите 5 седмици. За всички радиолюбители, които участват в контести или просто искат да знаят какво има в ефира. За всеки контест: кога започва и свършва (местно време и UTC), видове работа, обхвати и линк към правилата, с възможност да го добавиш в календара си. Данните идват от WA7BNM Contest Calendar и се обновяват автоматично, плюс местни контести на БФРЛ и клубовете."
```

Power class (QRP, low power) is not in the source data, so it is not guessed; use `tags.manual` to
label contests yourself. For the exact filtering rules see [SPEC.md](SPEC.md).

### Environment variables

| Variable | Default | Notes |
| --- | --- | --- |
| `ICS_TOKEN` | none, required | 32+ characters from `[A-Za-z0-9_-]`; lives in `.env` only |
| `OUTPUT_DIR` | `/data/public` | |
| `CACHE_DIR` | `/data/cache` | |
| `PORT` | `8090` | |
| `TZ` | | time zone of the container |
| `CONFIG_FILE` | `/config/config.yaml` | added for local development |

## 5. Endpoints

- `/` public page (bg), `/en/` public page (en). Until the first refresh finishes they answer `503`
  with `Retry-After: 60` and a "first refresh in progress" page. `/en` without a slash redirects to
  `/en/`.
- `/<ICS_TOKEN>/contests.ics` private ICS feed.
- `/favicon.svg`, `/favicon.ico` and `/robots.txt` (allows all) are served from the code, not from the output directory.
- `/status.json` static file with the last refresh time and counts. Its `stale` value is the one
  written at refresh time, so it can lag behind `/healthz`. It also lists `warnings`, for example a skipped entry of
  `data/extra_contests.yaml`.
- `/healthz` answers `200` when fresh and `503` when stale. Stale means the last successful refresh is
  older than 2 × `refresh_hours`. Before any success, the grace period is counted from process start.
  After a restart following a long downtime, `/healthz` is therefore `503` until the first refresh
  succeeds. The Docker `HEALTHCHECK` turns the container `unhealthy` on `503`.
  `/healthz` is also `503` when `status.json` is missing, unreadable or corrupt.
- The first-start page stays up for as long as the first refresh never succeeds (for example when
  contestcalendar.com is unreachable); check the container log.

## 6. Development and tests

Tests run offline; they never touch the network.

Locally:

```
pip install -e ".[test,lint]"      # or: pip install -r requirements-dev.txt
pytest
ruff check .
ruff format --check .
```

In a container (the `lzcc-test` service is in the `test` compose profile and runs with no network; naming
it with `docker compose run` is enough to select it). `docker compose` needs `.env` to exist (see
section 3), or use the `docker build --target test` path below:

```
docker compose run --rm --build lzcc-test
docker compose run --rm lzcc-test ruff check .
docker compose run --rm lzcc-test ruff format --check .
```

Or without compose:

```
docker build --target test -t lzcc-test .
docker run --rm --network none lzcc-test
```

## 7. Updating dependencies (lock files)

`requirements.txt` and `requirements-dev.txt` are hashed lock files in pip-tools format, generated from
`pyproject.toml`. The image installs them with plain `pip --require-hashes`, so it needs no extra
tool. Regenerate them with [uv](https://docs.astral.sh/uv/):

```
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -o requirements.txt
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --extra test --extra lint -c requirements.txt -o requirements-dev.txt
```

Without a local Python or uv:

```
docker run --rm -v "$PWD":/src -w /src python:3.12-slim sh -c "pip install uv && \
  uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -o requirements.txt && \
  uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --extra test --extra lint -c requirements.txt -o requirements-dev.txt"
```

`pip-compile` gives equivalent output only when run under Python 3.12, because it is not universal.

After updating, rebuild the image and run the tests (section 6).

## 8. Upgrading from 1.0

Deployment-visible changes in 1.1:

1. `config.yaml` must gain `operator.callsign` and `operator.contact_url`. Without them the service
   exits with code 2 and `error: config: operator.… is required`; a container restart-loops.
2. The User-Agent becomes `lz-contest-calendar/1.1.0 (<callsign>; +<contact_url>)`.
3. `/healthz` returns `503` (container `unhealthy`) when the last success is older than
   2 × `refresh_hours`, including right after a restart following a long downtime, until the first
   refresh succeeds. A corrupt `status.json` now gives `503` instead of `200`.
4. The `/healthz` body and `status.json` gain the `stale` field.
5. Before the first refresh, `/` and `/en/` answer `503` with `Retry-After: 60` (was `404`); `/en`
   redirects to `/en/`.
6. The image is built from the `runtime` target and no longer contains pytest. Use
   `docker compose run --rm lzcc-test`, not `docker compose run --rm lzcc pytest`.
7. Rebuild with `docker compose up -d --build`. Dependency versions are now pinned by the lock files.

From 1.1 on: no `config.yaml` change is required, `operator.qrz_url` and `display.links` are optional.
Rebuild the image (`docker compose up -d --build`) so it contains `data/extra_contests.yaml`.
`status.json` and the `/healthz` body gain `warnings` and `counts.extra_loaded` /
`counts.extra_included`.

## 9. Contributing a local contest

Contests that WA7BNM does not list (for example BFRA contests) are curated by hand in
`data/extra_contests.yaml`. To add one, open a pull request:

1. Add an entry to `data/extra_contests.yaml`, for example:

```
- name: Example Local Contest
  organizer: Radio Club Example (LZ0XXX)
  start: "2027-01-30T15:30+02:00"       # ISO 8601 with a UTC offset; LZT is +02:00 winter, +03:00 summer
  end: "2027-01-30T18:30+02:00"
  source_url: https://example.org/lz    # required: where the date was confirmed (https)
  modes: [CW, SSB]                      # optional
  bands: [80m]                          # optional
  rules_url: https://example.org/rules  # optional (https)
  log_deadline: 48h                     # optional: 48h or 7d after the end
  notes: Free text shown on the card.   # optional
```

2. Confirmed future dates only, with `source_url` (the page that confirms the date). No placeholders
   and no past-year entries: an entry that has already ended is skipped, and one more than 400 days
   ahead is rejected as a likely wrong year. `start` and `end` must carry a UTC offset. Leave
   `modes` or `bands` out when the source does not give them; the contest is then shown as
   incomplete.
3. Run `pytest`, `ruff check .` and `ruff format --check .` (see section 6). Put realistic test
   data in `tests/fixtures/extra_contests_sample.yaml`, never in `data/`.

Curated contests skip the mode and band filters but respect `window.days_ahead` and
`exclude.name_patterns`, get the `LZ` tag and show the organizer. If WA7BNM lists the same contest
(same start time, same name ignoring case and punctuation), the WA7BNM entry is kept and only the
`notes` are added. A broken entry is skipped with a warning in the log and in `status.json`; it
never stops the service.

## 10. Attribution and terms

Data comes from the [WA7BNM Contest Calendar](https://www.contestcalendar.com/), used under its
[Terms of Use](https://contestcalendar.com/terms.php). The public page must stay attributed. The ICS
feed is for personal use only and must never be linked publicly.

Built with Worca on the homelab.

## 11. License

MIT, see [LICENSE](LICENSE).

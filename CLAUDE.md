# Rules for agents working in this repo

- Read `SPEC.md` first. It is the source of truth; if something is unclear, say so in the PR
  description instead of inventing behaviour.
- **No secrets in the repo.** `ICS_TOKEN`, Telegram tokens and similar live only in `.env` on the
  deploy host. Never commit `.env`, `config.yaml` (only `config.example.yaml`), or cached data.
- Network: fetch contestcalendar.com only to create or refresh test fixtures, at most a handful of
  requests in total, with the User-Agent from SPEC.md. Tests must run offline.
- Respect the WA7BNM Terms of Use described in SPEC.md (attribution on the public page, ICS on a
  private token path only).
- Keep dependencies to the allowed list in SPEC.md (`ruff` is allowed as dev-only). Any dependency
  change regenerates both lock files (the commands are in the README). No frontend frameworks,
  CDNs, external fonts or scripts; the page's JS is small inline vanilla JS.
- Code style: type hints, no global state besides config. Layout:

  ```
  src/lzcc/
    fetch.py      # HTTP client, User-Agent from config, ETag/If-Modified-Since, raw response cache
    details.py    # contest detail pages: 7-day cache per ID, rate limit, request cap
    extra.py      # curated local contests from data/extra_contests.yaml: validation, safety checks
    parse.py      # 5-week, 8-day and detail page parsers, time windows
    filters.py    # both filter stages, normalisation, include.always, manual tags
    ics.py        # private ICS feed
    render.py     # HTML rendering (bg + en), Google Calendar links
    server.py     # read-only HTTP server, /healthz, security headers
    main.py       # refresh loop and wiring
  templates/      # Jinja2 templates (no UI text hard-coded here)
  i18n/bg.yaml    # all UI strings, Bulgarian
  i18n/en.yaml    # all UI strings, English (same keys as bg.yaml)
  data/extra_contests.yaml  # curated local contests, ships comment-only
  tests/          # pytest + tests/fixtures/
  ```

- `data/extra_contests.yaml` ships empty (comments only): confirmed future dates only, always with
  `source_url`; no placeholders or past-year entries. Test data goes to `tests/fixtures/`.
- CI (`.github/workflows/ci.yml`): every `uses:` is pinned to a full commit SHA with a `# vX.Y.Z`
  comment, resolved from the real upstream tag; never guess a SHA.
- UI text: every string the visitor sees comes from `i18n/*.yaml`; both files must have the same
  keys (a test checks it).
- `README.md` and `README.bg.md` are kept in sync: same sections, commands, config keys and code
  blocks. Any change to one updates the other in the same run.
- Every change: `pytest`, `ruff check .` and `ruff format --check .` all pass before you finish.
  Mention in the PR what you could not test.
- Do not touch anything outside this repository.

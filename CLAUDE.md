# Rules for agents working in this repo

- Read `SPEC.md` first. It is the source of truth; if something is unclear, say so in the PR
  description instead of inventing behaviour.
- **No secrets in the repo.** `ICS_TOKEN`, Telegram tokens and similar live only in `.env` on the
  deploy host. Never commit `.env`, `config.yaml` (only `config.example.yaml`), or cached data.
- Network: fetch contestcalendar.com only to create or refresh test fixtures, at most a handful of
  requests in total, with the User-Agent from SPEC.md. Tests must run offline.
- Respect the WA7BNM Terms of Use described in SPEC.md (attribution on the public page, ICS on a
  private token path only).
- Keep dependencies to the allowed list in SPEC.md.
- Code style: type hints, small modules (`fetch.py`, `parse.py`, `filters.py`, `render.py`,
  `ics.py`, `server.py`, `main.py`), no global state besides config.
- Every change: `pytest` passes before you finish. Mention in the PR what you could not test.
- Do not touch anything outside this repository.

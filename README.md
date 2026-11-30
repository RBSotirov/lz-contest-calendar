# lz-contest-calendar

Filtered ham radio contest calendar for LZ3RBS (KN12ln): a public page plus a private iCal feed.

Data: [WA7BNM Contest Calendar](https://www.contestcalendar.com/), used under its Terms of Use
(attributed public page, ICS for personal use only).

- Spec: [SPEC.md](SPEC.md)
- Agent rules: [CLAUDE.md](CLAUDE.md)
- Config: copy `config.example.yaml` to `config.yaml`; set `ICS_TOKEN` in `.env`
  (`openssl rand -hex 24` on the deploy host).

## Run

On the deploy host, copy the config (it is not committed) and put the token in `.env`:

```
cp config.example.yaml config.yaml
echo "ICS_TOKEN=$(openssl rand -hex 24)" > .env
docker compose up -d --build
```

Environment variables:

| Variable | Default | Notes |
| --- | --- | --- |
| `ICS_TOKEN` | none, required | 32+ characters from `[A-Za-z0-9_-]`; lives in `.env` only |
| `OUTPUT_DIR` | `/data/public` | |
| `CACHE_DIR` | `/data/cache` | |
| `PORT` | `8090` | |
| `TZ` | | time zone of the container |
| `CONFIG_FILE` | `/config/config.yaml` | added for local development |

Endpoints:

- `/` public page (bg), `/en/` public page (en)
- `/<ICS_TOKEN>/contests.ics` private ICS feed
- `/healthz` health check

## Test

Tests run offline; they never touch the network.

```
pip install -e ".[test]"
pytest
```

In the container: `docker compose run --rm lzcc pytest`

## Attribution

Data comes from the WA7BNM Contest Calendar. The ICS feed is for personal use only.

Built with Worca on the homelab.

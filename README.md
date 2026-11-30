# lz-contest-calendar

Filtered ham radio contest calendar for LZ3RBS (KN12ln): a public page plus a private iCal feed.

Data: [WA7BNM Contest Calendar](https://www.contestcalendar.com/), used under its Terms of Use
(attributed public page, ICS for personal use only).

- Spec: [SPEC.md](SPEC.md)
- Agent rules: [CLAUDE.md](CLAUDE.md)
- Config: copy `config.example.yaml` to `config.yaml`; set `ICS_TOKEN` in `.env`
  (`openssl rand -hex 24` on the deploy host).

Built with Worca on the homelab.

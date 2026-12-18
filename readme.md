# migrator-tool

A web tool for migrating an Odoo database from one version to a newer one (e.g. 10.0 → 16.0).
A staging copy of the old database is first brought up one version at a time (Upgrade
source); then a fresh database of the new version (the *template*) is copied and the data is
merged into it, table by table, in three stages: foundation (partners, companies, users),
configuration the template already has (accounts, taxes, journals…), then business data.

- Everything an engineer or an AI session needs: **[CLAUDE.md](CLAUDE.md)** — what it is, the
  pipeline end to end, version knowledge, code map, how to drive and check a real run, setup
  on a new PC, working rules and traps.
- Engine details by area: [docs/ENGINE.md](docs/ENGINE.md)
- Before the final migration: [TODO.md](TODO.md) · Open gaps: [ISSUES.md](ISSUES.md) · Staged plan: [MIGRATION_PLAN.md](MIGRATION_PLAN.md) ·
  History: [WORKLOG.md](WORKLOG.md)

Quick start (details in CLAUDE.md):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && createdb migrator
.venv/bin/python app.py          # http://127.0.0.1:5000
.venv/bin/python -m pytest tests/ -q
```

The active branch is `claude/critical-bug-fixes`; `main` is a stale earlier line.

# migrator-tool

A web tool for migrating an Odoo database from one version to a newer one (e.g. 16.0 → 20.0).
It copies a fresh database of the new version (the *template*) and merges the old data into
it, table by table, in three stages: foundation (partners, companies, users), configuration
the template already has (accounts, taxes, journals…), then business data.

- Everything an engineer or an AI session needs: **[CLAUDE.md](CLAUDE.md)** — start with its
  "Start here" section (current state, setup on a new PC, working rules).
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

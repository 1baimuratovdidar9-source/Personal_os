# Personal OS

**A local-first personal productivity and learning workspace built with Python, FastAPI, SQLite, and vanilla JavaScript.**

Personal OS brings tasks, goals, calendar planning, projects, habits, notes, flashcards, learning records, and selected integrations into one self-hosted application. It is designed to keep personal data on the user's machine by default.

> **Project status:** portfolio / release-candidate build. The core local workflows have automated tests, but external OAuth providers and every deployment environment have not been independently verified. See [known limitations](docs/KNOWN_LIMITATIONS_4_0.md).

## Highlights

- **Task and goal management** — create, edit, archive, and delete tasks and goals.
- **Calendar and planning** — calendar views, weekly planning, saved planning blocks, and conflict checks.
- **Projects and habits** — project workflows, milestones, and habit tracking.
- **Learning tools** — flashcards with spaced-repetition scheduling, study records, and knowledge notes.
- **Knowledge workspace** — Markdown notes and a graph of linked knowledge items.
- **Personal dashboard** — a consolidated view of work and study activity.
- **Backups and portability** — encrypted backup/transfer workflows and integrity checks.
- **Optional integrations** — Telegram notifications and Google / GitHub integrations that require the user's own credentials and explicit setup.
- **Local-first operation** — the app runs on `127.0.0.1`; external services are not required for core local features.

## Technology

- Python 3.11+
- FastAPI and Uvicorn
- SQLAlchemy and Alembic
- SQLite
- Pydantic
- Vanilla JavaScript, HTML, and CSS
- Pytest

## Screenshots:
1. Dashboard
<img width="1366" height="1421" alt="image" src="https://github.com/user-attachments/assets/e30e0a9f-e462-4948-b8d2-bb63d089bd00" />
2. Calendar / weekly planner
<img width="1366" height="912" alt="image" src="https://github.com/user-attachments/assets/cf9f25a1-d745-4627-b458-a4615efcc428" />
3. Flashcards / knowledge graph
<img width="1366" height="1136" alt="image" src="https://github.com/user-attachments/assets/8526471c-66e3-41a3-ae20-7e2b9d6d26c5" />

## Run locally

### Requirements

- Python 3.11 or newer
- `venv` support
- Linux, macOS, or Windows with a compatible Python environment

### Install

```bash
git clone <YOUR_GITHUB_REPOSITORY_URL>
cd personal-os
./setup.sh
./start.sh
```

Open <http://127.0.0.1:8000> in your browser.

The default database is stored outside the source tree in the user's application data directory. To use a different database path, set `PERSONAL_OS_DB` before starting the app.

### Run tests

```bash
.venv/bin/python -m pytest -q
node --check frontend/app.js
```

Some browser tests require additional browser tooling. See the test files and project documentation for details.

## Configuration and integrations

Integrations are optional. Configure credentials through environment variables in your local shell or deployment environment. **Never commit real credentials.** See [`.env.example`](.env.example) for variable names and [the integration guide](docs/INTEGRATIONS_3_3.md) for setup notes.

The Telegram integration uses:

- `PERSONAL_OS_TELEGRAM_BOT_TOKEN`
- `PERSONAL_OS_TELEGRAM_CHAT_ID`

Optional OAuth / assistant configuration uses variables documented in the source and integration guide, including `PERSONAL_OS_GOOGLE_CLIENT_ID`, `PERSONAL_OS_GOOGLE_CLIENT_SECRET`, `PERSONAL_OS_GITHUB_CLIENT_ID`, `PERSONAL_OS_GITHUB_CLIENT_SECRET`, and `PERSONAL_OS_OPENAI_API_KEY`.

## Data and security notes

- The application is intended for local use and binds to `127.0.0.1` by default.
- The main SQLite database is **not fully encrypted at rest** in this release. Encrypted backup files do not mean the live database is encrypted.
- OAuth and bot credentials must remain private and must not be committed.
- External integrations require the user's own setup and have not all been verified against live accounts in this repository release.
- Back up your database before upgrading or testing destructive operations.
- Do not expose the development server directly to the public internet without adding and reviewing production-grade authentication, HTTPS, deployment hardening, and access controls.

See [known limitations](docs/KNOWN_LIMITATIONS_4_0.md) and [release notes](docs/RELEASE_4_0.md).

## Repository structure

```text
app/          Application entry point, core services, and feature modules
frontend/     Browser interface (HTML, CSS, JavaScript)
migrations/   Database migration configuration and revisions
tests/        Automated and browser-oriented tests
docs/         Setup, architecture, integration, and release documentation
scripts/      Development and diagnostic utilities
examples/     Example import files and study templates
```

## Current release

This repository is based on **Personal OS 4.0.2 RC1**, including the task-management and goals/planning fixes. The SQLite schema remains at revision `0008` in this build. See `GOALS_PLAN_FIX_4_0_2.md` for the latest change summary.

## Roadmap

- Complete and validate full-database encryption.
- Improve conflict-aware, bidirectional synchronization.
- Validate Google, GitHub, and Telegram integrations with real test accounts.
- Improve deployment hardening and browser compatibility.
- Expand automated regression coverage.

## License

No license has been selected for this repository yet. Until a license is added, do not assume that the code is available for reuse, redistribution, or commercial use. Choose a license before publishing if you want to grant those permissions.

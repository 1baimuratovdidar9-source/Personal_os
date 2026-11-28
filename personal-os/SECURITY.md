# Security policy

## Scope and status

Personal OS is a local-first portfolio project. The current release candidate is not presented as a hardened public-internet service. The live SQLite database is not fully encrypted at rest in this version.

## Reporting a vulnerability

Do not publish access tokens, passwords, personal database files, or exploit details containing private data in public issues. Until a private security contact is configured for this repository, report only a minimal, non-sensitive description through a private channel agreed with the maintainer.

## Safe-use guidance

- Keep `.env`, OAuth credentials, Telegram bot tokens, database files, and backups out of version control.
- Use test accounts and synthetic data when evaluating integrations.
- Back up the database before upgrades and destructive operations.
- Do not expose the local development server to the public internet without a separate security review and production hardening.
- Treat encrypted backups and the unencrypted live SQLite database as two different security properties.

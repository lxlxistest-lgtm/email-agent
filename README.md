# Lightweight Email Agent

A self-hosted, privacy-first Outlook email intelligence workbench powered by FastAPI, SQLite, Microsoft Graph Delta Sync, and local LLMs (Ollama).

## Features

- **Read-Only Outlook Delta Sync**: Incremental sync across Inbox or all physical mail folders (`MAIL_SYNC_SCOPE=inbox|all`) with page-level atomic commits and rate-limit backoff.
- **Local AI Classification & Summaries**: Structured email classification, action-required detection, daily briefings, and single/batch summaries via local Ollama models (`CLASSIFIER_MODEL`, `SUMMARY_MODEL`, `ASSISTANT_MODEL`) with zero cloud fallback.
- **Hybrid Local RAG Assistant**: SQLite FTS + local vector embeddings (`EMBEDDING_MODEL`) for natural-language email Q&A and semantic search.
- **Multi-User Workspace Isolation**: Username/password accounts with PBKDF2-SHA256 hashing, HttpOnly/SameSite=Strict cookies, CSRF verification, and per-user isolated SQLite databases and encrypted Microsoft Graph token caches.
- **Per-Account Settings UI**:
  - Personal Ollama endpoint & per-task model selection with live latency probe and admin allowlist (`OLLAMA_ALLOWED_ORIGINS`).
  - Configurable sync lookback window (1–120 months), folder scope, sync schedule mode (fixed interval / daily scheduled / manual), quiet hours, timezone, and optional retention alignment / Delta cursor reset.
  - Configurable local email body retention cleanup (does not delete emails in Outlook).
- **Safety Guardrails by Default**: `DRY_RUN=true` and `AUTO_MOVE_ENABLED=false` out of the box, with full audit logging (`AuditEvent`) and undoable move operations.

## Quick Start (Docker Compose)

1. Prepare environment configuration from `.env.example`:

   ```sh
   cp .env.example .env
   ```

   Or generate a secure deployment `.env` with random secrets:

   ```sh
   python3 scripts/prepare_deploy.py --data-dir ./data
   ```

2. Review `.env`:
   - Set `LLM_BASE_URL` to your Ollama server (e.g. `http://ollama.local:11434`).
   - Set `GRAPH_CLIENT_ID` for Microsoft Graph OAuth (public client, `Mail.Read`).
   - For local HTTP development without TLS, set `AUTH_COOKIE_SECURE=false`. Keep `AUTH_COOKIE_SECURE=true` behind HTTPS reverse proxy (see [deploy/Caddyfile.example](deploy/Caddyfile.example) and [deploy/RUNBOOK.md](deploy/RUNBOOK.md)).

3. Build and start:

   ```sh
   docker compose build
   docker compose up -d
   docker compose ps
   curl --fail http://127.0.0.1:8080/health
   ```

## Safety Defaults

- `MAIL_SYNC_ENABLED=false` and `AI_WORKER_ENABLED=false` on fresh `.env.example` until you connect an account.
- `DRY_RUN=true` and `AUTO_MOVE_ENABLED=false` prevent modifying your Outlook mailbox by default.
- Prompt-injection aware: email bodies are treated as untrusted input; the assistant uses a strict JSON intent router and never executes raw SQL or shell commands.

## Running Tests

Using a Python 3.12+ environment with `requirements-dev.txt` installed (or inside the built Docker image):

```sh
python -m unittest discover -s tests -v
```

## License

MIT License — see [LICENSE](LICENSE).

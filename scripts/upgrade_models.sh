#!/bin/sh
# Run on the Docker host. Preserve all private env, original data and user workspaces.
set -eu
umask 077
AGENT_SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
AGENT_DEPLOY_DIR=${1:?Usage: upgrade_models.sh /absolute/production/email-agent}
case "$AGENT_DEPLOY_DIR" in /*) ;; *) echo 'Production path must be absolute.'; exit 1 ;; esac
cd "$AGENT_DEPLOY_DIR"
test -f .env
test "$(docker compose config --services)" = 'email-agent'
docker compose config --quiet
docker build -t email-agent:1.4.0 "$AGENT_SOURCE_DIR"
# Root/registry AND every isolated user mailbox, online SQLite backups with integrity checks.
docker compose exec -T email-agent python -m app.ops.backup_all
python3 "$AGENT_SOURCE_DIR/scripts/install_sources.py" --source "$AGENT_SOURCE_DIR" --target "$AGENT_DEPLOY_DIR"
python3 "$AGENT_SOURCE_DIR/scripts/select_image.py" --env "$AGENT_DEPLOY_DIR/.env" --image email-agent:1.4.0
docker compose up -d --no-build
docker compose ps
echo 'Wait for healthy; open Settings and test a personal Ollama connection. Mail safety switches are unchanged.'

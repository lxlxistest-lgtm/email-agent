#!/bin/sh
# Run on the Linux Docker host; source code and production data remain separate.
set -eu
umask 077
AGENT_SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
AGENT_DEPLOY_DIR=${1:?Usage: upgrade_login.sh /absolute/production/email-agent}
case "$AGENT_DEPLOY_DIR" in /*) ;; *) echo 'Production path must be absolute.'; exit 1 ;; esac
cd "$AGENT_DEPLOY_DIR"
test -f .env
test "$(docker compose config --services)" = 'email-agent'
docker compose config --quiet
# Existing image supports this backup command. New user workspaces do not exist yet.
docker compose exec -T email-agent python -m app.ops.backup
docker build -t email-agent:1.3.1 "$AGENT_SOURCE_DIR"
python3 "$AGENT_SOURCE_DIR/scripts/install_sources.py" --source "$AGENT_SOURCE_DIR" --target "$AGENT_DEPLOY_DIR"
python3 "$AGENT_SOURCE_DIR/scripts/select_image.py" --env "$AGENT_DEPLOY_DIR/.env" --image email-agent:1.3.1
docker compose up -d --no-build
docker compose ps
echo 'Wait for healthy, then test registration and login over the existing HTTPS address.'

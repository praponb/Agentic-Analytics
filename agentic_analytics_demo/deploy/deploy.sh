#!/usr/bin/env bash
# Deploy the sales dashboard to the Ubuntu server and (re)start it.
#
#   agentic_analytics_demo/deploy/deploy.sh            # default host prapon@192.168.1.49
#   DEPLOY_HOST=user@host deploy/deploy.sh
#
# Copies the project (no local data, venv or secrets) to ~/agentic-dashboard on the server,
# sends the tunnel credentials file with mode 600, then builds and starts the containers.
# deploy/source.env (Postgres login for the refresher) and deploy/demo-postgres.env exist only on the
# server and are never copied or deleted. If missing, they are created for the demo database.
# The image build runs `dbt build`, so a failing dbt test stops the deploy. The data lives in the
# `warehouse` volume and survives deploys; the refresher container rebuilds it every 15 minutes.
set -euo pipefail

HOST="${DEPLOY_HOST:-prapon@192.168.1.49}"
REMOTE_DIR="${DEPLOY_DIR:-agentic-dashboard}"
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG="$PROJECT/deploy/cloudflared/config.yml"

TUNNEL_ID="$(awk '/^tunnel:/ {print $2}' "$CONFIG")"
CREDS="$PROJECT/deploy/cloudflared/$TUNNEL_ID.json"
[ -f "$CREDS" ] || CREDS="$HOME/.cloudflared/$TUNNEL_ID.json"
[ -f "$CREDS" ] || { echo "Tunnel credentials $TUNNEL_ID.json not found (deploy/cloudflared/ or ~/.cloudflared/)." >&2; exit 1; }

echo "==> Copying project to $HOST:~/$REMOTE_DIR"
rsync -az --delete \
  --exclude .venv/ --exclude '__pycache__/' --exclude .pytest_cache/ --exclude target/ \
  --exclude logs/ --exclude dbt_packages/ --exclude data_lake/ --exclude 'warehouse.duckdb*' \
  --exclude .env --exclude docker/.env --exclude .mcp.json --exclude .user.yml \
  --exclude 'deploy/.env' --exclude 'deploy/source.env' --exclude 'deploy/demo-postgres.env' --exclude 'deploy/cloudflared/*.json' \
  "$PROJECT/" "$HOST:$REMOTE_DIR/"

echo "==> Sending tunnel credentials (mode 600)"
ssh "$HOST" "umask 077 && cat > $REMOTE_DIR/deploy/cloudflared/$TUNNEL_ID.json && chmod 600 $REMOTE_DIR/deploy/cloudflared/$TUNNEL_ID.json" < "$CREDS"

echo "==> Demo database secrets (created once on the server, mode 600, never printed)"
ssh "$HOST" "REMOTE_DIR=$REMOTE_DIR sh -s" <<'EOS'
set -eu
cd "$REMOTE_DIR/deploy"
umask 077
if [ ! -f demo-postgres.env ]; then
  printf 'POSTGRES_PASSWORD=%s\nREADER_PASSWORD=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > demo-postgres.env
  echo "created deploy/demo-postgres.env"
fi
if [ ! -f source.env ]; then  # never overwrites a source.env pointing at a real database
  reader=$(sed -n 's/^READER_PASSWORD=//p' demo-postgres.env)
  printf 'PGHOST=demo-postgres\nPGPORT=5432\nPGDATABASE=sales_demo\nPGUSER=dashboard_reader\nPGPASSWORD=%s\n' "$reader" > source.env
  echo "created deploy/source.env (demo database)"
fi
EOS

echo "==> Building and starting containers (runs dbt build; first run takes a few minutes)"
ssh "$HOST" "cd $REMOTE_DIR/deploy \
  && printf 'HOST_UID=%s\nHOST_GID=%s\n' \"\$(id -u)\" \"\$(id -g)\" > .env \
  && docker compose up -d --build --remove-orphans \
  && for i in \$(seq 1 60); do \
       [ \"\$(docker inspect -f '{{.State.Health.Status}}' agentic-dashboard-dashboard-1 2>/dev/null)\" = healthy ] && break; sleep 2; \
     done \
  && docker compose logs --no-log-prefix --tail 5 refresher \
  && docker compose ps --format '{{.Service}}: {{.State}} {{.Status}}' \
  && echo -n 'health: ' && curl -s http://127.0.0.1:8502/_stcore/health && echo"

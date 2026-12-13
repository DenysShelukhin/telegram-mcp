#!/bin/sh
# Run only in a fresh extraction. Never read existing accounts.
set -eu
test ! -e .local && test ! -e .env || exit 1
export COMPOSE_PROJECT_NAME="tgmcp_smoke_$$"
tmp=$(mktemp -d)
trap 'docker compose down >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
python3 scripts/init.py
test "$(stat -c %a .local/secrets)" = 700
test "$(stat -c %a .local/secrets/http_token)" = 600
docker compose config -q
docker compose build
docker compose up -d --wait --wait-timeout 90
docker compose exec -T telegram-mcp-http python - --container <scripts/check.py
echo synthetic >.local/state/marker
python3 scripts/init.py rotate
docker compose restart
docker compose up -d --wait --wait-timeout 90
docker compose exec -T telegram-mcp-http python - --container <scripts/check.py
sh scripts/state.sh backup "$tmp/state.tar"
test "$(stat -c %a "$tmp/state.tar")" = 600
mv .local "$tmp/original"
mv .env "$tmp/env"
sh scripts/state.sh restore "$tmp/state.tar"
diff -r "$tmp/original" .local
cmp "$tmp/env" .env
docker compose up -d --wait --wait-timeout 90
docker compose exec -T telegram-mcp-http python - --container <scripts/check.py
docker compose down
mv .local "$tmp/restored"
mv .env "$tmp/restored-env"

#!/bin/sh
# Validate the deployment and same-namespace HTTP ingress with no Telegram access.
set -eu
umask 077
work=$(mktemp -d)
project="tgmcp_live_smoke_$$"
cd "$(dirname "$0")/.."
root=$(pwd)
live="$work/live"
cat >"$work/isolated.yaml" <<'YAML'
services:
  telegram-mcp-live:
    network_mode: none
    restart: "no"
YAML

compose() {
    docker compose --env-file "$live/compose.env" -p "$project" \
        -f "$root/deploy/compose.live.yaml" -f "$root/deploy/compose.live-http.yaml" \
        -f "$work/isolated.yaml" "$@"
}

cleanup() {
    compose down >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT
python3 scripts/init.py live "$live" personal
sha256sum "$live/secrets/http_token" "$live/secrets/telegram_personal_db_key" >"$work/key-digests"
python3 scripts/init.py live "$live" personal
sha256sum -c "$work/key-digests" >/dev/null
printf '%s\n' 12345 >"$live/secrets/telegram_personal_api_id"
printf '%s\n' synthetic-api-hash >"$live/secrets/telegram_personal_api_hash"
printf '%s\n' synthetic-phone >"$live/secrets/telegram_personal_phone"
python3 scripts/init.py live-check "$live" personal
chmod 644 "$live/secrets/telegram_personal_api_hash"
if python3 scripts/init.py live-check "$live" personal >"$work/permissions.log" 2>&1; then
    echo "Unsafe secret file mode was accepted" >&2
    exit 1
fi
chmod 600 "$live/secrets/telegram_personal_api_hash"

docker compose --env-file "$live/compose.env" -p "$project" \
    -f deploy/compose.live.yaml -f deploy/compose.live-http.yaml config -q
compose build
compose run --rm -T --entrypoint telegram-core telegram-mcp-live auth --help >"$work/help"
grep -q -- '--qr' "$work/help"
compose run --rm -T --entrypoint telegram-core telegram-mcp-live doctor --account personal |
    python3 -c 'import json, sys; report = json.load(sys.stdin); assert report["status"] == "ok" and not report["online"]'
if compose run --rm -T telegram-mcp-live >"$work/disabled.log" 2>&1; then
    echo "Live launcher started without opt-in" >&2
    exit 1
fi
grep -q live_profile_requires_operator_opt_in "$work/disabled.log"
TELEGRAM_MCP_ENABLE_LIVE=1 compose up -d --wait
container=$(compose ps -q telegram-mcp-live)
test "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$container")" = none
test "$(docker inspect --format '{{len .HostConfig.PortBindings}}' "$container")" = 0
image=$(docker inspect --format '{{.Image}}' "$container")
# A distinct process in the origin namespace reaches its loopback listener.
docker run --rm -i --network "container:$container" --cap-drop ALL \
    --user "$(id -u):$(id -g)" --read-only \
    --mount "type=bind,src=$live/secrets/http_token,dst=/run/secrets/http_token,readonly" \
    --entrypoint python "$image" - --live <scripts/check.py
echo "Isolated live setup, QR flag, private modes, opt-in, HTTP auth and same-namespace discovery passed"

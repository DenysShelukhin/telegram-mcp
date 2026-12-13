# Operator-configured Telegram profile

The full TDLib adapter and MCP tool implementation are available through the explicit live entry points. The default setup in [INSTALL.md](../INSTALL.md) uses generated data. Confirm your own authorization and the current service and data terms in [Responsible use](../RESPONSIBLE_USE.md) before connecting any account. The project is independent of Telegram and OpenAI. You are responsible for the configuration, infrastructure, access controls and effects of operating it.

## Configuration example

Use a Linux amd64 host, rootless or appropriately restricted Docker access, and an account you are authorized to operate. Follow the published [Telegram API registration instructions](https://core.telegram.org/api/obtaining_api_id) and [TDLib documentation](https://core.telegram.org/tdlib) for your own application. Store the application ID, hash, phone and independently generated database encryption key in mode-600 files under a private directory you own. The example reads files named `telegram_personal_api_id`, `telegram_personal_api_hash`, `telegram_personal_phone` and `telegram_personal_db_key` for `personal`. The `test` alias uses corresponding `telegram_test_*` names and has a Saved Messages write restriction. Keep per-alias session state distinct, including between different deployments.

After confirming the scope, point these variables at new private mode-700 directories. Run from the source root with the same private environment throughout.

```sh
export MCP_LOCAL_UID="$(id -u)" MCP_LOCAL_GID="$(id -g)"
export MCP_LIVE_STATE_DIR=/path/to/private/state
export MCP_LIVE_SECRETS_DIR=/path/to/private/secrets
export TELEGRAM_MCP_ENABLE_LIVE=1
docker compose -p tgmcp-live -f deploy/compose.live.yaml config -q
docker compose -p tgmcp-live -f deploy/compose.live.yaml build
```

The following command is interactive and connects to Telegram. The account operator handles the authorization flow. Protect the resulting TDLib database and its encryption key.

```sh
docker compose -p tgmcp-live -f deploy/compose.live.yaml run --rm \
  --entrypoint telegram-core telegram-mcp-live auth --account personal
```

The local MCP client launches the following command with the same environment and a working directory set to the source root.

```sh
docker compose -p tgmcp-live -f deploy/compose.live.yaml run --rm -T telegram-mcp-live
```

Do not run multiple TDLib clients against the same database. Review discovery and select a read-only, expressly permitted initial call. Use the [tool contracts](../TOOLS.md) and record the actual client behavior. `TELEGRAM_MCP_ALLOW_WRITES=1` opts into server-side write capability. Every write still requires authorized recipient, content and intent. Enable file tools deliberately with `TELEGRAM_MCP_FILES=1`. The voice provider uses a separate key and budget. The provided Compose example leaves it unconfigured. See [voice guidance](../prompts/VOICE.md) for offline verification.

## HTTP and infrastructure

`telegram-mcp-live-http` binds to loopback on port 8000 with DNS-rebinding protection and requires a private 64-character lowercase hexadecimal token at `/run/secrets/http_token`. It uses the same live opt-in, account and policy configuration as stdio. Generate the token locally, for example with `openssl rand -hex 32`, and write it to a protected file without printing it. The authenticated `/ready` route checks process availability. Account readiness requires separate authorized verification. The example Compose service publishes no ports. Run a local client with stdio or design a trusted ingress that can access the service's loopback namespace.

A private Docker runtime, a loopback MCP origin and a separately managed HTTPS/authentication edge are deployment patterns used for this architecture. If using [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/) or another secure tunnel, install it from its official source and configure your own identity, token handling, access policy, origin verification and MCP session routing. Treat public ingress and browser-client integration as separate deployments requiring validation. Keep the origin local and preserve Bearer checks and DNS-rebinding protection. Use the [OpenAI API documentation](https://developers.openai.com/api/docs/) if an authorized deployment needs a provider. Set a reviewed cost ceiling before any provider calls.

## Release evidence

RC.3 verifies the live launchers with generated state, offline discovery and mocked accounts and providers. The release acceptance does not log into Telegram, send messages or spend money. Review [SECURITY.md](../SECURITY.md) for dependency exposure and [backup guidance](../prompts/BACKUP-RESTORE.md) for the synthetic recovery exercise. Production backup and retention policies are the operator's responsibility.

The opt-in `telegram-mcp-acceptance` and `telegram-mcp-http-acceptance` developer commands perform actual writes to the configured `test` account’s Saved Messages. Use them only in a separately authorized live acceptance. The HTTP helper targets the authenticated loopback server in its network namespace. The default release suite uses offline mocks.

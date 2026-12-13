# Personal Telegram deployment

Use a dedicated Linux amd64 server, VM, VPS, existing Docker host or local Linux workstation with Docker Engine, BuildKit, Compose 2.20.2+, Python 3.12 and a regular user authorized to use Docker. Build requires registry/package access. Live use requires reachability to Telegram and authorization for the exact use and data. See [Responsible use](../RESPONSIBLE_USE.md). Select [offline evaluation](../INSTALL.md) whenever live prerequisites are missing. Use [the agent entry point](../PERSONAL_DEPLOYMENT_PROMPT.md) for assisted setup.

## Prepare a private installation

Verify the release and build its test target according to [installation](../INSTALL.md) and [release verification](../RELEASE.md). Work from the verified source root. Use a private directory outside that checkout. Supply an existing, user-owned parent directory. Use a unique Compose project name per installation.

```sh
LIVE_ROOT="$HOME/telegram-mcp-live"
python3 scripts/init.py live "$LIVE_ROOT" personal

live() {
  docker compose --env-file "$LIVE_ROOT/compose.env" -p tgmcp-live -f deploy/compose.live.yaml "$@"
}
live config -q
live build
```

This creates owner-only directories and config, a TDLib database key for the selected alias, and a separate HTTP token. Existing keys are kept. `compose.env` contains the host UID/GID, bind paths and flags. Keep it private. Compose gives exported shell variables precedence over env-file values. Review unintended overrides before deploying. The Docker process uses that UID/GID, gets a read-only application filesystem and secrets mount, and writes only to its owned session state and temporary space.

Follow [Telegram authorization](TELEGRAM-AUTH.md) for your own credentials and login. The folder mounted at `/var/lib/telegram-mcp` stores TDLib and application state. Persistence requires the same bind paths, alias and key on every restart. A second process using the same state may lock the database. Choose either the stdio owner or the HTTP owner for a session. Stop it before running another online TDLib command. Use a separate state root for another installation. Both configured aliases can become callable if both sets of secrets are present; provision only the required alias. MCP tool defaults use `personal`; supply `account: "test"` explicitly for that alias.

## Start read-only and verify

In your private editor set `TELEGRAM_MCP_ENABLE_LIVE=1` after the scope is approved. Leave writes, file exchange and the transcription budget disabled initially. Use `live config -q` after configuration changes. The [authorization guide](TELEGRAM-AUTH.md) verifies account readiness before the runtime takes ownership of its database.

For a local stdio client, configure the executable `docker`, with the source root as its working directory and the following arguments. Substitute your private env file path.

```sh
docker compose --env-file "$LIVE_ROOT/compose.env" -p tgmcp-live \
  -f deploy/compose.live.yaml run --rm -T telegram-mcp-live
```

Let the MCP client own stdin/stdout. It can discover the operator catalog even if login has not succeeded. Use [client acceptance](../prompts/CLIENT-ACCEPTANCE.md) to exercise one explicitly authorized, minimal read. For remote use follow [secure transport](SECURE-TRANSPORT.md) and [ChatGPT setup](CHATGPT.md). HTTP process health, MCP discovery and actual account readiness are three separate checks.

## Optional capabilities and handover

- `TELEGRAM_MCP_FILES=1` adds the file tools. Verify actual receipt using generated documents and [file exchange](../prompts/FILE-EXCHANGE.md).
- `TELEGRAM_MCP_ALLOW_WRITES=1` permits policy-allowed writes. Keep it off unless the user grants a specific scope. The test alias is restricted to its Saved Messages. The personal alias is technically broader. Use a single authorized test destination, preserve the operation key on uncertain delivery and disable writes afterward. Write schemas may be discoverable with writes disabled; policy is enforced at execution.
- Leave the provider key absent and `TELEGRAM_TRANSCRIPTION_BUDGET_MICRO_USD=0` unless separately authorized. If enabled, provision the key as `telegram_transcription_api_key` through the same mode-600 file procedure and use a reviewed budget within the runtime cap. Start with [voice acceptance](../prompts/VOICE.md) and use metadata-only reads with `transcribe_voice=false` when applicable.
- Recreate the applicable container after env-file changes and refresh client discovery if the catalog changed. Close the stdio client before reopening it to avoid concurrent TDLib ownership. Keep the same private state for restart.
- Hand over the pinned version, host type, profile, alias labels, private storage locations, startup/restart commands and verified acceptance layers. Omit credentials, real identifiers and content. See [backup and recovery](../prompts/BACKUP-RESTORE.md) for the synthetic exercise and [engineering operations](ENGINEERING.md) for live state.

The optional direct live acceptance developer commands may perform real self-writes. They are outside the release regression. Use the scoped [client acceptance checklist](../prompts/CLIENT-ACCEPTANCE.md) first.

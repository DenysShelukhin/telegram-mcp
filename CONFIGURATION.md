# Configuration

The operator-configured TDLib profile has a [separate setup guide](docs/LIVE-OPERATION.md).

## Synthetic profile

The initializer creates .env with LOCAL_UID and LOCAL_GID, .local/state for synthetic markers, and .local/secrets/http_token. It accepts no service credentials. Use a private directory. The Compose service runs unprivileged with a read-only filesystem, no network outside its own loopback, no ports, all capabilities dropped and temporary storage under /tmp. No reverse proxy or tunnel is part of the supported configuration.

personal and test are labels for generated examples. No settings activate real accounts or channels. The synthetic entry points ignore the reference file, send, diagnostic and transcription controls. No budget is needed.

Rotate the local token with `python3 scripts/init.py rotate` followed by `docker compose restart`. Use `sh scripts/state.sh backup ../fixture-state.tar` to stop the project and save the fixture state, including the local credential. The YAML service and its CLI use the current Compose project name. Keep the same name for initialization, operation and backup. Store the file privately. In an empty fresh extraction of the same version, use `sh scripts/state.sh restore ../fixture-state.tar` only with your own trusted backup on the same UID/GID. Avoid carrying state across projects. Upgrade or roll back by stopping the current stack and running the verified target archive in a fresh directory. Regenerate demo state when possible.

Initialize the live profile with `python3 scripts/init.py live ABSOLUTE_PATH personal` and check private file modes with `python3 scripts/init.py live-check ABSOLUTE_PATH personal`. The operator provisions account secrets and changes `TELEGRAM_MCP_ENABLE_LIVE` to `1` only after authorization. The protected env file and state paths stay outside the checkout. The optional [HTTP overlay](docs/SECURE-TRANSPORT.md) is separate from default local stdio.

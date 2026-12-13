# Installation

This guide installs the default offline synthetic profile. For the separate, explicit TDLib profile see [live operation](docs/LIVE-OPERATION.md).

Use a fresh directory on Linux amd64. Requirements are Docker Engine with BuildKit, Compose 2.20.2+, Python 3.12 and a regular user with Docker access. Dependency downloads require network access at build time. Do not put credentials or personal data in this directory. Use a dedicated Docker host for untrusted builds.

Verify the release checksum through an independent channel, then run in the directory containing both assets

```sh
sha256sum -c SHA256SUMS
mkdir -m 700 mcp-source
tar -xf telegram-mcp-1.0.0-rc.4-source.tar -C mcp-source
cd mcp-source
sha256sum -c MANIFEST.sha256
sh scripts/smoke.sh
```

Smoke creates a local token, checks readiness, tests an unauthenticated rejection and a synthetic message, rotates the token, restarts, backs up, restores and shuts down. Run it before manual setup. After interruption use a fresh extraction.

## Manual evaluation

Use a fresh extraction. If you ran smoke there successfully, the directory is ready for manual setup. Replace the example project name with a name unique to this run and keep it set for the following commands.

```sh
export COMPOSE_PROJECT_NAME=tgmcp-evaluation
python3 scripts/init.py
docker compose build
docker compose up -d --wait
docker compose exec -T telegram-mcp-http python - <scripts/check.py
docker compose down
```

HTTP is limited to 127.0.0.1:8000/mcp inside the container. The check reads the Bearer token from /run/secrets/http_token. No host port or remote gateway is needed. After setup a local MCP client can start this stdio command from the project directory

```sh
docker compose run --rm -T --entrypoint telegram-mcp telegram-mcp-http
```

List the tools and request telegram_get_messages with chat_id set to the string 42. No Telegram authorization is supported. Do not add credentials, connect a real session, expose the service publicly or provide real chat data for testing. See [Responsible use](RESPONSIBLE_USE.md).

For clients that configure a command and arguments separately, use executable `docker` and arguments `compose`, `-p`, your project name (for example `tgmcp-evaluation`), `run`, `--rm`, `-T`, `--entrypoint`, `telegram-mcp`, `telegram-mcp-http`. Set the working directory to the absolute path of the extraction. For host-side accessibility, use stdio. The authenticated loopback HTTP endpoint lives inside the container.

## Your own Telegram account

Follow [live operation](docs/LIVE-OPERATION.md), [Telegram authorization](docs/TELEGRAM-AUTH.md), [secure transport](docs/SECURE-TRANSPORT.md) and, for an eligible workspace, [ChatGPT setup](docs/CHATGPT.md). Use `sh scripts/live-smoke.sh` to exercise the live launchers and HTTP contract without real credentials or external traffic.

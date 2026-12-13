# Unofficial Telegram MCP — AI-Agent-Ready Open Source Project

**Source code. Engineering knowledge. Ready-to-use AI agent prompts.**

[Українська](README.uk.md) · [Master Prompt](MASTER_PROMPT.md) · [Manual installation](INSTALL.md)

Build and test a local MCP server using a generated private conversation. The project includes a four-tool offline demo and the full TDLib integration exercised with synthetic adapters. It is independent of Telegram and OpenAI.

## Quick start with an AI coding agent

1. Open an AI coding agent with terminal, Git and filesystem access.
2. Give it the public repository URL or the path to the candidate you received.
3. Copy the [Master Prompt](MASTER_PROMPT.md) into the agent.
4. Let the agent inspect, build and validate the project.

Copy this bootstrap to start from GitHub. For a staged candidate, give the agent its extracted source directory.

```text
Use the source at https://github.com/DenysShelukhin/telegram-mcp and use its release tag.
Read MASTER_PROMPT.md at its root and execute it using the local synthetic research profile.
```

The [specialized prompts](prompts/README.md) cover focused jobs. Agent requirements and completion evidence are in [AGENTS.md](AGENTS.md). Client behavior depends on the client and transport available in your environment.

## Manual installation

On Linux amd64 with Python 3.12, Docker Engine with BuildKit and Compose 2.20.2+, follow [installation](INSTALL.md). After verifying the supplied archive and manifest, run `sh scripts/smoke.sh` in a fresh extraction. The same guide gives commands for local stdio and authenticated HTTP inside the container. Try listing chats or reading fixture chat `42`.

## Profiles and limitations

- **Local synthetic research** supports stdio and container-loopback Streamable HTTP. The four tools return generated data under the `personal` and `test` aliases. The HTTP service uses a local token and Compose publishes no ports.
- **Reference regression** covers file bytes and images, voice jobs, search, recipient resolution and mock writes. Its adapters and providers are injected for tests. File retrieval in an everyday client needs separate verification. ChatGPT may require **Allow file materialization**.
- **Operator-configured TDLib** exposes the full implementation through explicit live entry points. Use your own account, infrastructure and credentials only after confirming the applicable permissions. See [live operation](docs/LIVE-OPERATION.md).

See the [engineering guide](docs/ENGINEERING.md), [tool contracts](TOOLS.md), [security model](SECURITY.md) and [release verification](RELEASE.md). Original source, documentation and prompts are distributed under [Apache-2.0](LICENSE), AS IS under its terms. You are responsible for your deployment and use. [Third-party notices](THIRD_PARTY_NOTICES.md) and [Responsible use](RESPONSIBLE_USE.md) cover separate component, service and data terms.

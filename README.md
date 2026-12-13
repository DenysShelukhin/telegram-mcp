# Unofficial Telegram MCP — AI-Agent-Ready Open Source Project

**Source code. Engineering knowledge. Ready-to-use AI agent prompts.**

Use a compatible AI client to interact with your own authorized Telegram account through MCP, or explore with generated data. The project is independent of Telegram and OpenAI.

[Українська](README.uk.md) · [Master Prompt](MASTER_PROMPT.md) · [Personal Deployment Prompt](PERSONAL_DEPLOYMENT_PROMPT.md)

## Try Telegram MCP

Run the offline demo without a Telegram account. Build, verify four read-only tools using synthetic chat `42`, and connect a compatible local client.

```text
Use https://github.com/DenysShelukhin/telegram-mcp at the latest verified release tag. Read MASTER_PROMPT.md and run the Quick Demo. Build and test the isolated synthetic profile and give me a working local client command.
```

## Deploy Your Own Telegram MCP

Use your own Linux host, Telegram application credentials and account. The agent prepares the installation and continues after you authorize the account and connect the client. Live use requires appropriate infrastructure and permissions for the account, data and intended use. ChatGPT custom MCP availability depends on the web account and workspace.

```text
Use https://github.com/DenysShelukhin/telegram-mcp at the latest verified release tag. Read PERSONAL_DEPLOYMENT_PROMPT.md and deploy my personal Telegram MCP. Use my authorized host, guide me through private Telegram login, configure secure transport and verify my chosen client. Continue past the synthetic preflight to the real deployment.
```

[Live setup](docs/LIVE-OPERATION.md) · [Telegram authorization and QR](docs/TELEGRAM-AUTH.md) · [Secure transport](docs/SECURE-TRANSPORT.md) · [ChatGPT integration](docs/CHATGPT.md)

## Manual installation and guides

Start with [manual installation](INSTALL.md), then choose [offline demo setup](INSTALL.md#manual-evaluation) or [operator setup](docs/LIVE-OPERATION.md). See [specialized prompts](prompts/README.md), [engineering knowledge](docs/ENGINEERING.md), [tool contracts](TOOLS.md), [security](SECURITY.md) and [release verification](RELEASE.md).

RC.4 is a source prerelease. The default profile runs offline at runtime. Acceptance using your account, transport and client is separate. ChatGPT may require **Allow file materialization**. Original source, documentation and prompts are distributed under [Apache-2.0](LICENSE), AS IS. See [third-party notices](THIRD_PARTY_NOTICES.md) and [Responsible use](RESPONSIBLE_USE.md) for component, service and data terms.

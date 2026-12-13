# Deploy prompt

## Objective

Run and verify the supported synthetic service on the user’s own isolated Docker host.

## Required context

[Installation](../INSTALL.md), [configuration](../CONFIGURATION.md), compose.yaml and [Configure](CONFIGURE.md).

## Scope

Use container-loopback Streamable HTTP or local stdio for the synthetic run. For an authorized live setup follow [operator deployment](../docs/LIVE-OPERATION.md). A remote HTTPS service requires its own assessment.

## Constraints

Use a fresh project directory and a unique Compose project name. Preserve network isolation, no host ports, unprivileged execution and Bearer authentication.

## Execution steps

1. Declare the intended transport. Initialize local state per INSTALL.md. Run `docker compose config -q` under the dedicated project name.
2. For HTTP, build and start the service with the manual sequence in INSTALL.md. Read `docker compose ps` and run its in-container check, which verifies rejection without a token, MCP initialization, discovery and a fixture call.
3. For stdio, give the user the command in INSTALL.md and check the four-tool catalog with an SDK or local client harness. For a requested HTTPS endpoint, document TLS termination, authentication, session handling and exposure requirements for separate review and use a local transport for this run.
4. Tear down the dedicated stack unless the task calls for keeping it running.

For a personal deployment continue with [LIVE-SETUP](LIVE-SETUP.md), [TELEGRAM-AUTH](TELEGRAM-AUTH.md) and [SECURE-TUNNEL](SECURE-TUNNEL.md). This prompt’s four-tool acceptance applies to the demo.

## Acceptance criteria

Readiness passes and the selected transport yields four tools. No ports are published.

## Failure handling

Use sanitized Compose logs and [Repair](REPAIR.md) for failed readiness or HTTP. Leave exposure disabled if the client requires an external URL.

## Expected final report

Host, transport, readiness and authentication results, client command and final stack state.

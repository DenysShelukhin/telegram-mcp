# Secure transport prompt

## Objective

Choose and verify a transport that keeps the live MCP server authenticated.

## Required context

[Secure transport guide](../docs/SECURE-TRANSPORT.md), [live setup](LIVE-SETUP.md) and target client compatibility.

## Scope

Use local stdio, a verified loopback origin or a separately approved remote ingress.

## Constraints

Do not publish the raw origin, disable authentication or broaden Host/Origin allowances. Keep access and tunnel credentials private. Obtain operator approval before exposure.

## Execution steps

1. Use stdio when the client can launch it locally. For HTTP validate the authenticated origin, intended namespace and port ownership, then initialize, discover and close one session.
2. For OpenAI Secure MCP Tunnel, use the documented stdio wrapper or a verified authenticated HTTP integration, workspace association and scoped runtime credentials. Confirm client readiness.
3. For Cloudflare or a generic HTTPS edge, validate TLS and incoming authentication, correct origin Host, preserved session headers, streaming and single backend routing. Probe wrong auth and approved discovery before connecting the client.
4. Document launch, restart, credential rotation and route rollback. Keep transport checks separate from account and client acceptance.

## Acceptance criteria

The intended authorized client can establish a session through the chosen path and unauthorized traffic is denied, or the exact external gate is recorded.

## Failure handling

Check loopback namespace, edge TLS, policy rejection, tenant association and routing in order. Withdraw just the test route if rollback is needed.

## Expected final report

Topology, observed positive/negative checks, selected trust boundary, pending provider/UI steps and shutdown instructions.

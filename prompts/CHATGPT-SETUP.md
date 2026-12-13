# ChatGPT setup prompt

## Objective

Connect the operator’s MCP endpoint in an eligible ChatGPT web account or workspace.

## Required context

[ChatGPT guide](../docs/CHATGPT.md), [secure transport](SECURE-TUNNEL.md) and [client acceptance](CLIENT-ACCEPTANCE.md).

## Scope

Prepare a private test plugin with the minimum allowed capabilities.

## Constraints

Let the operator complete UI permissions and authentication. Do not infer plan access or bypass policy, authentication or materialization prompts.

## Execution steps

1. Check the current web UI, workspace role and allowed connection methods. Verify the tunnel association or authenticated HTTPS server before scan.
2. Provide the operator’s app name, description, endpoint or tunnel and expected tools. Guide Plugins → Add custom MCP server, connection/authentication, Scan Tools and Create.
3. In a new ordinary chat, select the plugin and confirm an authorized read-only call. Compare discovery after supported refresh if tool settings changed.
4. Use CLIENT-ACCEPTANCE for separately approved real writes, bytes and optional voice. Do not publish a workspace app as part of private acceptance.

## Acceptance criteria

Observed ChatGPT discovery and authorized first read, or a named workspace/connection gate with an independent local result.

## Failure handling

Check server health, route, auth, workspace association, role and stale scan. Use a compatible local client if the account lacks access.

## Expected final report

Client surface, connection method and evidence per layer, required UI actions, scope and remaining limitations.

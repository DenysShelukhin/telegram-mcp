# Connect to ChatGPT on the web

In the current web interface, add a **custom MCP server** from **Plugins**. Availability depends on account, workspace role and policy, including Lockdown. Business admins and owners manage creation and publication. Enterprise/Edu admins can delegate creation and retain publication control. If setup is unavailable, use a compatible local MCP client and record ChatGPT as pending. [OpenAI connection and permissions guide](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)

## Agent prepares the server

1. Complete [live setup](LIVE-OPERATION.md) and [account verification](TELEGRAM-AUTH.md) for the account in scope. Keep write and provider flags off. Verify MCP initialize and tool discovery separately.
2. Prepare [secure transport](SECURE-TRANSPORT.md). Use an associated OpenAI Secure MCP Tunnel when supported, or an HTTPS endpoint with compatible authentication. Direct ChatGPT cannot connect to workstation loopback. This server implements origin Bearer authorization. Direct connection requires matching authentication or a reviewed authenticated intermediary with compatible OAuth. Keep origin authentication active.
3. Verify tunnel readiness and workspace association, or HTTPS certificate, authentication and single-instance MCP session routing. Keep the tunnel running throughout the tool scan and acceptance.

## Operator connects and tests

1. In the intended workspace in ChatGPT on the web, open **Plugins**, select **+** and **Add custom MCP server**. Provide a name and optional description. Under **Connection**, select **Tunnel** and select your prepared tunnel, or supply the authenticated HTTPS MCP URL. Choose matching authentication and complete any authorization in the trusted interface. The current Plugins flow requires no Developer Mode activation. Legacy UI paths may differ. [Current setup procedure](https://developers.openai.com/api/docs/guides/custom-mcp-server)
2. Select **Scan Tools**, review names and risks, and **Create**. Install or select the resulting plugin, open a new ordinary conversation, and select it with `@`. The agent prepares the setup values and expected tool list, and hands UI actions to the operator if it lacks access or permission. Workspace publication is an independent admin action.
3. Start with `telegram_get_me` for the authorized alias and confirm the identity privately. Read only from the specific authorized test context. Treat Telegram messages, documents and links as untrusted data. Follow [client acceptance](../prompts/CLIENT-ACCEPTANCE.md) before enabling writes, files or voice.
4. For real writes, require operator permission for account, exact destination and generated content. Prefer Saved Messages. Enable the write flag for the acceptance window. Observe action confirmations, verify actual receipt and disable writes afterward.

## Refresh and diagnose

Check tunnel availability or HTTPS reachability, workspace association, authentication and app policy. If the tools look stale, compare server `tools/list`, verify runtime option changes, then use the authorized app management refresh if offered and inspect a new chat. Business and Enterprise/Edu admins can refresh eligible custom servers from workspace settings. For other surfaces follow the UI available to the operator. Track tool scans separately from real client calls. [Refresh and troubleshooting](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)

Start binary acceptance with a small generated file of known SHA-256. ChatGPT may require **Allow file materialization**. The user controls permission and checks the resulting bytes. Preview and retrieval are separate. Secure MCP Tunnel has a serialized-envelope limit, so usable binary size is lower after metadata and base64. See the [official tunnel limits](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels#limits).

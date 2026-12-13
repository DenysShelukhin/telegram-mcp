# Choose secure MCP connectivity

| Path | When to use it | Evidence |
| --- | --- | --- |
| Docker stdio | Compatible MCP client runs on the host | Automated discovery and policy coverage |
| Loopback Streamable HTTP | Local authenticated client or a trusted ingress on a dedicated Linux Docker host | Authenticated origin regression and isolated namespace verification |
| OpenAI Secure MCP Tunnel | Supported OpenAI client needs private access | Author deployment verified a host-side HTTP path. Public stdio configuration below uses the official client; workspace acceptance remains user-specific |
| Cloudflare Tunnel or another authenticated HTTPS edge | Remote client can authenticate to your endpoint | Generic adaptation. External routing, policy and session acceptance are operator checks |
| Unauthenticated HTTP, public raw port or consumer client without compatible authentication | No supported path | Use local stdio or stop at the compatibility boundary |

## Dedicated Linux host HTTP origin

After account setup, use this overlay instead of a running stdio owner. It shares the host network namespace so the port is reachable from host processes, while the existing MCP process binds only to IPv4 loopback. This requires native Linux Docker host networking and exclusive use of host port 8000. On a shared host, prefer stdio unless the host network and port are approved. Stop if port 8000 is already in use. Adding Docker port publishing to a loopback-only bridge container will not make the origin reachable.

```sh
ss -ltn '( sport = :8000 )'
live_http() {
  docker compose --env-file "$LIVE_ROOT/compose.env" -p tgmcp-live \
    -f deploy/compose.live.yaml -f deploy/compose.live-http.yaml "$@"
}
live_http config -q
live_http up -d --build --wait
python3 scripts/check.py --live --token-file "$LIVE_ROOT/secrets/http_token"
```

The script checks 401 without the token, authenticated readiness, initialize, session headers, discovery, Host/Origin denials and session closure. It never calls TDLib. `http://127.0.0.1:8000/mcp` is the origin, and `/ready` is an authenticated process health check. Confirm that `ss` shows a loopback listener only. A containerized ingress must run in the same network namespace or reach a supported origin via another documented path. Its own `127.0.0.1` typically points to itself. See [Docker host networking](https://docs.docker.com/engine/network/drivers/host/).

For restart or rotation, pause callers, stop the owned service, replace the private origin token using a secure generator and atomic file replacement, update the trusted clients or proxy without logging the token, then use `live_http up -d --force-recreate --wait`. Rerun the probe, establish a new MCP session and check old-token rejection. For rollback, stop ingress first, restore the previous verified config and private token only if still trusted, recreate the origin, then reopen the ingress. Keep active credentials out of logs and preserve an encrypted recovery copy separately.

## OpenAI Secure MCP Tunnel

Secure MCP Tunnel provides an outbound connection to OpenAI for supported products. Cloudflare is unnecessary on this path. An authorized operator creates the tunnel in [OpenAI Platform tunnel settings](https://platform.openai.com/settings/organization/tunnels), associates the intended ChatGPT workspace and Platform organization, and provisions a scoped runtime key. Tunnel management and tunnel use require their respective Platform permissions. ChatGPT plugin creation has separate workspace permissions. Obtain approval for external access and any associated expenditure first. Install the supported `tunnel-client` from [official releases](https://github.com/openai/tunnel-client/releases/latest).

Prefer the stdio profile for this package. The tunnel client starts one Docker stdio owner, so no origin TCP port or HTTP Bearer provisioning is needed. Place an executable wrapper outside Git. Set its absolute paths to your verified source and private Compose env file:

```sh
#!/bin/sh
set -eu
cd /path/to/verified/source
exec docker compose --env-file /path/to/private/compose.env -p tgmcp-live \
  -f deploy/compose.live.yaml run --rm -T telegram-mcp-live
```

Exit any other live MCP client first. Provide the Platform runtime key to the tunnel client using its documented protected environment/secret source, typically `CONTROL_PLANE_API_KEY`. Keep the value out of shell history, process argv and reports. With the operator’s tunnel ID and the real wrapper path set in `TUNNEL_ID` and `MCP_WRAPPER`:

```sh
tunnel-client help quickstart
tunnel-client init --sample sample_mcp_stdio_local --profile telegram-local \
  --tunnel-id "$TUNNEL_ID" --mcp-command "$MCP_WRAPPER"
tunnel-client doctor --profile telegram-local --explain
tunnel-client run --profile telegram-local
```

Verify local health, readiness and the connection in the client’s local admin UI. Keep that UI loopback-only and the client running through ChatGPT tool scan and real acceptance. Use a user service on a persistent host if needed, with protected configuration, bounded redacted logs and a restart policy. If using HTTP instead, preserve the origin Bearer gate and verify documented header handling for the selected tunnel-client version (or use a separately reviewed trusted adapter). The author-hosted HTTP service does not supply configuration or credentials for this distribution. Prefer stdio if upstream authentication cannot be configured. Outbound HTTPS reachability and a connected tunnel do not establish app discovery. Verify discovery separately. For recovery stop the tunnel first, retain the last known approved profile, rotate exposed runtime keys and reassociate the correct workspace if needed. [Official Secure MCP Tunnel guide](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)

## Cloudflare Tunnel or a different HTTPS edge

Cloudflare Tunnel connects your origin to a hostname or private network you manage. It does not create an OpenAI tunnel association. For a client that can authenticate remotely, create a dedicated named tunnel via [Cloudflare’s dashboard workflow](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/), install [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/) on the approved origin host, and provision its connector credential through the official protected install method. Keep that credential distinct from the MCP token. Route only the approved application, with service URL `http://127.0.0.1:8000` and origin `httpHostHeader` set to `127.0.0.1:8000`. Confirm both processes share the expected namespace. Keep the edge certificate valid. Keep the application Bearer gate active and never use a public route as an unauthenticated relay. [Cloudflare origin settings](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/)

For any HTTPS edge, authenticate each request and forward the correct origin credential only after successful authentication. Proxy the approved `/mcp` route, preserve methods, `Accept`, MCP protocol and session headers, return session headers to clients, disable caching and buffering that interferes with streaming, and route every session to one backend instance. Preserve DNS-rebinding checks and the absence of accepted browser origins. Do not strip untrusted origins to bypass rejection. Check unauthenticated denial, authenticated initialize/discovery/DELETE, invalid origin behavior, an address outside the allowed host boundary and session behavior after restart. If using Cloudflare Access, verify that the client supports the configured Access flow as well as origin authentication or a reviewed translation. A redirect to an interactive login or an unsupported header scheme is a compatibility blocker. Use the OpenAI tunnel for ChatGPT when direct authentication cannot be mapped safely.

Run the connector under its own service with restart-on-failure after local readiness. Trace failures in order from local readiness to edge reachability, TLS, authorization, MCP initialize and session routing. To withdraw public exposure, disable the specific app route or stop its connector, remove its DNS/edge mapping as appropriate, and revoke exposed connector credentials. Keep local MCP verification available during rollback.

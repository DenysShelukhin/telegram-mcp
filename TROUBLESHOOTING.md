# Troubleshooting

| Observation | Check |
|---|---|
| Only four tools | Expected. The full catalog uses the separate operator launchers or the regression factory |
| Missing UID or token | Run scripts/init.py as a regular user in a fresh extraction |
| No reachable host port | Expected. Run the in-container check or use stdio |
| HTTP 401 after rotation | Restart the container. The previous local credential has expired |
| Channel ID or unknown account rejected | Use the generated private fixture 42 and either personal or test |
| Live opt-in error | Use the fixture launchers, or configure the [explicit TDLib profile](docs/LIVE-OPERATION.md) after confirming the required permissions |
| Build cannot find a pin | Check registry access and availability of the exact version. Do not bypass integrity checks |

## Focus a synthetic regression

From the source root run the test build and select the modules that match the failure. This example selects voice behavior.

```sh
docker build --target test -t local-mcp:test .
docker run --rm --network none --tmpfs /tmp:mode=1777 --entrypoint pytest \
  -e PYTHONPATH=/app/tests local-mcp:test -q -p no:cacheprovider \
  tests/test_conversation_voice.py tests/test_transcription.py tests/test_voice_search.py
```

Inspect `docker compose ps` and `docker compose logs --tail 50 telegram-mcp-http` only under the project created for this evaluation. Redact credentials, payloads and host details before sharing logs.

## Personal deployment

| Symptom | Check and resume |
| --- | --- |
| Missing, wrong or insecure credentials | Run the metadata-only live check, then the offline doctor. Follow [authorization](docs/TELEGRAM-AUTH.md) in a private terminal |
| QR rotated or waits for password | Scan the latest QR; complete 2FA through hidden local input. Use phone login if TDLib cannot complete QR |
| Lock or stale database | Stop the other process using that state. Preserve the bind path and database key |
| Origin not reachable from ingress | Compare namespaces and check the listener. Validate the loopback port and use the optional [HTTP overlay](docs/SECURE-TRANSPORT.md) on an approved dedicated host |
| HTTP 401, 421 or 403 | Check token, origin Host and Origin policy respectively. Repeat authenticated discovery without logging headers |
| ChatGPT has old tools or misses the tunnel | Verify live tool flags, workspace association, connector health and [refresh permissions](docs/CHATGPT.md) |
| File tool passed but no downloadable file | Check the client’s materialization permission, fixture size, then retrieve and hash actual bytes |
| Timeout during a real write | Preserve the original key and delivery evidence. Reconcile with the authorized destination before considering a retry |

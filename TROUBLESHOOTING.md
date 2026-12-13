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

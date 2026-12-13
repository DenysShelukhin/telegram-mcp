import pytest
from starlette.testclient import TestClient
from telegram_mcp import http_server


@pytest.mark.parametrize("entrypoint", [http_server.main, http_server.live_main])
def test_http_entrypoint(monkeypatch, entrypoint):
    seen = {}
    monkeypatch.setattr(http_server.Path, "read_text", lambda path: "a"*64)
    monkeypatch.setattr(http_server.uvicorn, "run", lambda app, **opts: seen.update(app=app, **opts))
    monkeypatch.setenv("TELEGRAM_MCP_ENABLE_LIVE", "1")
    entrypoint()
    assert not seen["access_log"] and not seen["proxy_headers"]
    with TestClient(seen["app"]) as client:
        auth = ("Authorization", "Bearer " + "a"*64)
        for headers in ([], [("Authorization", "Bearer wrong")], [auth, auth]):
            for method in ("GET", "POST", "DELETE"):
                assert client.request(method, "/mcp", headers=headers).status_code == 401
        assert client.get("/ready", headers=[auth]).status_code == 200
    with pytest.raises(ValueError):
        http_server.protected(None, "")


def test_http_transport_security_is_fail_closed_to_known_local_hosts() -> None:
    security = http_server.HTTP_TRANSPORT_SECURITY
    assert security.enable_dns_rebinding_protection is True
    assert security.allowed_hosts == ["127.0.0.1:*", "localhost:*", "telegram-mcp-http:*"]
    assert security.allowed_origins == []


@pytest.mark.parametrize("mode",[None,"0","true"])
def test_send_disabled(monkeypatch,mode):
    from telegram_mcp.policy import Capability, PolicyDeniedError, Policy
    if mode is None:
        monkeypatch.delenv("TELEGRAM_MCP_ALLOW_WRITES")
    else:
        monkeypatch.setenv("TELEGRAM_MCP_ALLOW_WRITES",mode)
    for alias in ("test","personal"):
        Policy().require(alias,Capability.READ)
        for action in (Capability.SEND,Capability.REPLY):
            with pytest.raises(PolicyDeniedError):
                Policy().require(alias,action)


def test_live_http_requires_opt_in(monkeypatch):
    from telegram_core.errors import ConfigurationError

    monkeypatch.delenv("TELEGRAM_MCP_ENABLE_LIVE", raising=False)
    with pytest.raises(ConfigurationError, match="live_profile_requires_operator_opt_in"):
        http_server.live_main()

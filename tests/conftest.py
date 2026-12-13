import pytest

@pytest.fixture(autouse=True)
def synthetic_write_policy(monkeypatch):
    monkeypatch.setenv("TELEGRAM_MCP_ALLOW_WRITES","1")

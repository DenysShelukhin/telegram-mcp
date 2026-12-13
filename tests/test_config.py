from __future__ import annotations

import os

import pytest

from telegram_core.config import AccountConfig, default_account
from telegram_core.errors import ConfigurationError


def _write(path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def test_account_config_reads_file_backed_secrets(tmp_path, monkeypatch):
    secret_dir = tmp_path / "secrets"
    values = {
        "API_ID": "12345",
        "API_HASH": "hash-value",
        "PHONE": "mock-phone-0-0",
        "DB_KEY": "database-key",
    }
    for name, value in values.items():
        path = secret_dir / name.lower()
        _write(path, value)
        monkeypatch.setenv(f"TELEGRAM_TEST_{name}_FILE", str(path))
    monkeypatch.setenv("TELEGRAM_MCP_STATE_ROOT", str(tmp_path / "state"))

    config = AccountConfig.from_environment("test")

    assert config.api_id == 12345
    assert config.api_hash == "hash-value"
    assert config.phone == "mock-phone-0-0"
    assert config.state_dir == tmp_path / "state" / "accounts" / "test"
    assert config.idempotency_db == tmp_path / "state" / "app" / "idempotency.sqlite3"


def test_personal_account_uses_isolated_state_and_idempotency(tmp_path, monkeypatch):
    secret_dir = tmp_path / "personal-secrets"
    for name, value in {
        "API_ID": "12345",
        "API_HASH": "personal-hash",
        "PHONE": "mock-phone-0-1",
        "DB_KEY": "personal-database-key",
    }.items():
        path = secret_dir / name.lower()
        _write(path, value)
        monkeypatch.setenv(f"TELEGRAM_PERSONAL_{name}_FILE", str(path))
    monkeypatch.setenv("TELEGRAM_MCP_STATE_ROOT", str(tmp_path / "state"))

    config = AccountConfig.from_environment("personal")

    assert config.state_dir == tmp_path / "state" / "accounts" / "personal"
    assert config.tdlib_dir == tmp_path / "state" / "accounts" / "personal" / "tdlib"
    assert config.idempotency_db == tmp_path / "state" / "accounts" / "personal" / "idempotency.sqlite3"


def test_default_account_is_personal_and_can_be_overridden(monkeypatch):
    monkeypatch.delenv("TELEGRAM_MCP_DEFAULT_ACCOUNT", raising=False)
    assert default_account() == "personal"
    monkeypatch.setenv("TELEGRAM_MCP_DEFAULT_ACCOUNT", "test")
    assert default_account() == "test"


@pytest.mark.parametrize("alias", ["../test", "Test", "", "a" * 33])
def test_account_alias_cannot_escape_state_layout(alias):
    with pytest.raises(ConfigurationError):
        AccountConfig.from_environment(alias)


def test_config_error_does_not_include_secret_value(tmp_path, monkeypatch):
    missing = tmp_path / "does-not-exist"
    monkeypatch.setenv("TELEGRAM_TEST_API_ID_FILE", str(missing))
    with pytest.raises(ConfigurationError) as exc:
        AccountConfig.from_environment("test")
    assert "does-not-exist" in str(exc.value)
    assert all(value not in str(exc.value) for value in os.environ.values() if value and "SECRET" in value)

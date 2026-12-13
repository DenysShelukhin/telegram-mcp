"""File-backed configuration for account-isolated Telegram clients."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigurationError

_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
DEFAULT_ACCOUNT_ALIAS = "personal"


def _read_secret(path: Path, label: str) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise ConfigurationError(f"Missing secret file for {label}: {path}") from exc
    except OSError as exc:
        raise ConfigurationError(f"Cannot read secret file for {label}: {path}") from exc
    if not value:
        raise ConfigurationError(f"Secret file for {label} is empty: {path}")
    return value


@dataclass(frozen=True, slots=True)
class AccountConfig:
    alias: str
    api_id: int
    api_hash: str
    phone: str
    database_encryption_key: str
    state_dir: Path
    use_test_dc: bool = False
    request_timeout: float = 30.0

    @property
    def tdlib_dir(self) -> Path:
        return self.state_dir / "tdlib"

    @property
    def idempotency_db(self) -> Path:
        if self.alias == "test":
            # Preserve the legacy test-account database in place.
            return self.state_dir.parent.parent / "app" / "idempotency.sqlite3"
        return self.state_dir / "idempotency.sqlite3"

    @classmethod
    def from_environment(cls, alias: str) -> AccountConfig:
        if not _ALIAS_RE.fullmatch(alias):
            raise ConfigurationError(f"Invalid account alias: {alias!r}")

        prefix = f"TELEGRAM_{alias.upper()}_"
        state_root = Path(os.environ.get("TELEGRAM_MCP_STATE_ROOT", "/var/lib/telegram-mcp"))

        def secret_path(name: str, default_name: str) -> Path:
            return Path(os.environ.get(prefix + name + "_FILE", f"/run/secrets/{default_name}"))

        api_id_raw = _read_secret(secret_path("API_ID", f"telegram_{alias}_api_id"), f"{alias}.api_id")
        try:
            api_id = int(api_id_raw)
        except ValueError as exc:
            raise ConfigurationError(f"api_id for account {alias!r} must be an integer") from exc
        if api_id <= 0:
            raise ConfigurationError(f"api_id for account {alias!r} must be positive")

        use_test_dc = os.environ.get(prefix + "USE_TEST_DC", "false").lower() in {"1", "true", "yes"}
        return cls(
            alias=alias,
            api_id=api_id,
            api_hash=_read_secret(secret_path("API_HASH", f"telegram_{alias}_api_hash"), f"{alias}.api_hash"),
            phone=_read_secret(secret_path("PHONE", f"telegram_{alias}_phone"), f"{alias}.phone"),
            database_encryption_key=_read_secret(
                secret_path("DB_KEY", f"telegram_{alias}_db_key"), f"{alias}.database_encryption_key"
            ),
            state_dir=state_root / "accounts" / alias,
            use_test_dc=use_test_dc,
        )


def default_account() -> str:
    return os.environ.get("TELEGRAM_MCP_DEFAULT_ACCOUNT", DEFAULT_ACCOUNT_ALIAS)

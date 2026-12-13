"""Operator-configured TDLib accounts with an explicit live-use gate."""

import os

from .config import AccountConfig
from .errors import ConfigurationError
from .tdlib_adapter import TdlibAdapter


def require_live() -> None:
    if os.environ.get("TELEGRAM_MCP_ENABLE_LIVE") != "1":
        raise ConfigurationError("live_profile_requires_operator_opt_in")


class AccountManager:
    def adapter(self, alias: str) -> TdlibAdapter:
        require_live()
        return TdlibAdapter(AccountConfig.from_environment(alias))

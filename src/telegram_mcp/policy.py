"""Server-side authorization policy independent from MCP and TDLib."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping

from telegram_core.errors import TelegramCoreError


class Capability(StrEnum):
    READ = "read"
    SEND = "send"
    REPLY = "reply"
    ADMIN = "admin"


class PolicyDeniedError(TelegramCoreError):
    """The local policy rejected an account, capability, or destination."""


@dataclass(frozen=True, slots=True)
class AccountPolicy:
    capabilities: frozenset[Capability]
    writes_to_saved_messages_only: bool = True


DEFAULT_ACCOUNT_POLICIES: Mapping[str, AccountPolicy] = MappingProxyType(
    {
        "personal": AccountPolicy(
            capabilities=frozenset({Capability.READ, Capability.SEND, Capability.REPLY}),
            writes_to_saved_messages_only=False,
        ),
        "test": AccountPolicy(
            capabilities=frozenset({Capability.READ, Capability.SEND, Capability.REPLY}),
            writes_to_saved_messages_only=True,
        ),
    }
)


class Policy:
    def __init__(self, accounts: Mapping[str, AccountPolicy] = DEFAULT_ACCOUNT_POLICIES) -> None:
        self._accounts = MappingProxyType(dict(accounts))

    def require(self, account: str, capability: Capability) -> AccountPolicy:
        if capability in (Capability.SEND, Capability.REPLY) and os.getenv("TELEGRAM_MCP_ALLOW_WRITES") != "1":
            raise PolicyDeniedError("Sending is disabled by the operator")
        account_policy = self._accounts.get(account)
        if account_policy is None:
            raise PolicyDeniedError("Account is not enabled by local policy")
        if capability not in account_policy.capabilities:
            raise PolicyDeniedError(f"Capability {capability.value!r} is disabled for account {account!r}")
        return account_policy

    def require_write_destination(
        self,
        account: str,
        capability: Capability,
        chat_id: str,
        saved_messages_chat_id: str | None,
    ) -> None:
        if capability not in {Capability.SEND, Capability.REPLY}:
            raise ValueError("write destination checks require SEND or REPLY capability")
        account_policy = self.require(account, capability)
        if account_policy.writes_to_saved_messages_only and chat_id != saved_messages_chat_id:
            raise PolicyDeniedError(
                f"Writes for account {account!r} are restricted to its own Saved Messages chat"
            )

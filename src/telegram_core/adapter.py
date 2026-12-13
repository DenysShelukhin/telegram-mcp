"""Telegram adapter contract kept independent from TDLib and future MCP code."""

from __future__ import annotations

from typing import Callable, Protocol, runtime_checkable
from pathlib import Path

from .files import VerifiedFile

from .models import AccountIdentity, Chat, ChatPage, MessagePage, RecentPrivateIncomingPage, WriteResult


@runtime_checkable
class TelegramAdapter(Protocol):
    account: str

    def start(self) -> None: ...

    def close(self) -> None: ...

    def get_me(self) -> AccountIdentity: ...

    def get_saved_messages(self) -> Chat: ...

    def list_chats(self, *, limit: int = 20, cursor: str | None = None) -> ChatPage: ...

    def get_chat(self, chat_id: str) -> Chat: ...

    def search_chats(self, query: str, *, limit: int = 10) -> tuple[Chat, ...]: ...

    def get_messages(
        self,
        chat_id: str,
        *,
        limit: int = 20,
        before_message_id: str | None = None,
    ) -> MessagePage: ...

    def search_messages(
        self,
        query: str,
        *,
        chat_id: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> MessagePage: ...

    def find_voice_messages(self, *, limit: int = 10, cursor: str | None = None,
                            chat_id: str | None = None, date_from: int | None = None,
                            date_to: int | None = None, incoming_only: bool = False) -> dict[str, object]: ...

    def recent_private_incoming(
        self,
        *,
        limit: int = 5,
    ) -> RecentPrivateIncomingPage: ...

    def send_message(self, chat_id: str, text: str, *, idempotency_key: str) -> WriteResult: ...

    def download_attachment(self, chat_id: str, message_id: str, attachment_id: str,
                            *, staged_reader: Callable[[Path], bytes] | None = None) -> tuple[VerifiedFile, bytes]: ...

    def send_document(self, chat_id: str, path: Path, info: VerifiedFile, *, caption: str = "",
                      idempotency_key: str, staged_reader: Callable[[Path], bytes] | None = None) -> WriteResult: ...

    def reply_message(
        self,
        chat_id: str,
        reply_to_message_id: str,
        text: str,
        *,
        idempotency_key: str,
    ) -> WriteResult: ...

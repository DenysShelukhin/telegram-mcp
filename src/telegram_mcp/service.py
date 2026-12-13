"""Policy-enforcing application service over the Telegram adapter contract."""

from __future__ import annotations

import re
import unicodedata
import threading
from datetime import datetime
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from telegram_core.accounts import AccountManager
from telegram_core.adapter import TelegramAdapter
from telegram_core.config import DEFAULT_ACCOUNT_ALIAS
from telegram_core.models import Chat, ChatKind

from .policy import Capability, Policy

AdapterFactory = Callable[[str], TelegramAdapter]
_MAX_HISTORY_PAGES = 5
_LATEST_REPLY_SCAN_LIMIT = 50
_ACCOUNT_LOCKS = {name: threading.RLock() for name in ("personal", "test")}


def _default_adapter_factory(account: str) -> TelegramAdapter:
    return AccountManager().adapter(account)


class TelegramService:
    def __init__(
        self,
        adapter_factory: AdapterFactory = _default_adapter_factory,
        policy: Policy | None = None,
    ) -> None:
        self._adapter_factory = adapter_factory
        self._policy = policy or Policy()
        self._voice_integration = None
        self._voice_init_lock = threading.Lock()

    def voice_integration(self):
        with self._voice_init_lock:
            if self._voice_integration is None:
                from .conversation_voice import ConversationVoice
                self._voice_integration = ConversationVoice(self)
            return self._voice_integration

    @contextmanager
    def _adapter(self, account: str, capability: Capability) -> Iterator[TelegramAdapter]:
        self._policy.require(account, capability)
        with _ACCOUNT_LOCKS[account]:
            adapter = self._adapter_factory(account)
            try:
                adapter.start()
                yield adapter
            finally:
                adapter.close()

    def get_me(self, *, account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, object]:
        with self._adapter(account, Capability.READ) as adapter:
            return adapter.get_me().to_dict()

    def list_chats(
        self,
        *,
        account: str = DEFAULT_ACCOUNT_ALIAS,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, object]:
        with self._adapter(account, Capability.READ) as adapter:
            return adapter.list_chats(limit=limit, cursor=cursor).to_dict()

    def get_chat(self, chat_id: str, *, account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, object]:
        with self._adapter(account, Capability.READ) as adapter:
            return adapter.get_chat(chat_id).to_dict()

    def get_messages(
        self,
        chat_id: str | None = None,
        *,
        chat_query: str | None = None,
        account: str = DEFAULT_ACCOUNT_ALIAS,
        limit: int = 20,
        before_message_id: str | None = None,
        transcribe_voice: bool = True,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> dict[str, object]:
        _require_one_chat_selector(chat_id, chat_query)
        with self._adapter(account, Capability.READ) as adapter:
            resolved_chat = None
            if chat_query is not None:
                candidates = adapter.search_chats(chat_query, limit=10)
                resolution = _resolve_chat_query(chat_query, candidates)
                if resolution[0] != "ok":
                    return {
                        "status": resolution[0],
                        "query": chat_query,
                        "candidates": [candidate.to_dict() for candidate in resolution[1]],
                        "items": [],
                        "next_cursor": None,
                        "complete": True,
                    }
                resolved_chat = resolution[1][0]
                chat_id = resolved_chat.chat_id

            assert chat_id is not None
            history = _aggregate_history(
                adapter,
                chat_id,
                limit=limit,
                before_message_id=before_message_id,
                date_from=date_from,
                date_to=date_to,
            )
            if resolved_chat is not None:
                history["status"] = "ok"
                history["chat"] = resolved_chat.to_dict()
        # Release the account/session lock before starting or waiting on jobs.
        return self.voice_integration().enrich(history, start=transcribe_voice)

    def search_messages(
        self,
        query: str,
        *,
        account: str = DEFAULT_ACCOUNT_ALIAS,
        chat_id: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
        file_name_only: bool = False,
    ) -> dict[str, object]:
        if file_name_only and (not chat_id or not query.strip()):
            raise ValueError("filename search requires chat_id and a nonempty query")
        with self._adapter(account, Capability.READ) as adapter:
            if file_name_only:
                assert chat_id is not None
                return _aggregate_history(
                    adapter, chat_id, limit=limit, before_message_id=cursor,
                    filename=unicodedata.normalize("NFKC", query).casefold().strip(),
                )
            return adapter.search_messages(
                query,
                chat_id=chat_id,
                limit=limit,
                cursor=cursor,
            ).to_dict()

    def find_voice_messages(self, *, account: str = DEFAULT_ACCOUNT_ALIAS, limit: int = 10,
                            cursor: str | None = None, chat_id: str | None = None,
                            date_from: int | None = None, date_to: int | None = None,
                            incoming_only: bool = False) -> dict[str, object]:
        with self._adapter(account, Capability.READ) as adapter:
            return adapter.find_voice_messages(limit=limit, cursor=cursor, chat_id=chat_id,
                date_from=date_from, date_to=date_to, incoming_only=incoming_only)

    def recent_private_incoming(
        self,
        *,
        account: str = DEFAULT_ACCOUNT_ALIAS,
        limit: int = 5,
    ) -> dict[str, object]:
        with self._adapter(account, Capability.READ) as adapter:
            return adapter.recent_private_incoming(limit=limit).to_dict()

    def send_message(
        self,
        text: str,
        idempotency_key: str,
        *,
        chat_id: str | None = None,
        chat_query: str | None = None,
        account: str = DEFAULT_ACCOUNT_ALIAS,
    ) -> dict[str, object]:
        _require_one_chat_selector(chat_id, chat_query)
        with self._adapter(account, Capability.SEND) as adapter:
            resolved_chat, resolution_error = _resolve_chat_selector(adapter, chat_id, chat_query)
            if resolution_error is not None:
                return resolution_error
            assert resolved_chat is not None
            self._require_write_destination(account, Capability.SEND, adapter, resolved_chat.chat_id)
            return adapter.send_message(
                resolved_chat.chat_id,
                text,
                idempotency_key=idempotency_key,
            ).to_dict()

    def reply_message(
        self,
        text: str,
        idempotency_key: str,
        *,
        chat_id: str | None = None,
        chat_query: str | None = None,
        reply_to_message_id: str | None = None,
        account: str = DEFAULT_ACCOUNT_ALIAS,
    ) -> dict[str, object]:
        _require_one_chat_selector(chat_id, chat_query)
        with self._adapter(account, Capability.REPLY) as adapter:
            resolved_chat, resolution_error = _resolve_chat_selector(adapter, chat_id, chat_query)
            if resolution_error is not None:
                return resolution_error
            assert resolved_chat is not None
            self._require_write_destination(account, Capability.REPLY, adapter, resolved_chat.chat_id)
            if reply_to_message_id is None:
                reply_to_message_id = _find_latest_incoming_message_id(adapter, resolved_chat)
            return adapter.reply_message(
                resolved_chat.chat_id,
                reply_to_message_id,
                text,
                idempotency_key=idempotency_key,
            ).to_dict()

    def _require_write_destination(
        self,
        account: str,
        capability: Capability,
        adapter: TelegramAdapter,
        chat_id: str,
    ) -> None:
        account_policy = self._policy.require(account, capability)
        saved_messages_chat_id = None
        if account_policy.writes_to_saved_messages_only:
            saved_messages_chat_id = adapter.get_saved_messages().chat_id
        self._policy.require_write_destination(
            account,
            capability,
            chat_id,
            saved_messages_chat_id,
        )


def _normalize_chat_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip().removeprefix("@")
    return re.sub(r"\s+", " ", normalized)


def _require_one_chat_selector(chat_id: str | None, chat_query: str | None) -> None:
    if (chat_id is None) == (chat_query is None):
        raise ValueError("exactly one of chat_id or chat_query must be provided")


def _resolve_chat_selector(
    adapter: TelegramAdapter,
    chat_id: str | None,
    chat_query: str | None,
) -> tuple[Chat | None, dict[str, object] | None]:
    if chat_query is None:
        assert chat_id is not None
        return adapter.get_chat(chat_id), None
    candidates = adapter.search_chats(chat_query, limit=10)
    status, matches = _resolve_chat_query(chat_query, candidates)
    if status != "ok":
        return None, {
            "status": status,
            "query": chat_query,
            "candidates": [candidate.to_dict() for candidate in matches],
        }
    return matches[0], None


def _find_latest_incoming_message_id(adapter: TelegramAdapter, chat: Chat) -> str:
    if chat.kind is not ChatKind.PRIVATE:
        raise ValueError(
            "latest-message reply without reply_to_message_id is available only for an unambiguous private chat"
        )
    cursor = None
    seen: set[tuple[str, str]] = set()
    scanned = 0
    for _ in range(_MAX_HISTORY_PAGES):
        remaining = _LATEST_REPLY_SCAN_LIMIT - scanned
        if remaining <= 0:
            break
        page = adapter.get_messages(chat.chat_id, limit=remaining, before_message_id=cursor)
        new_messages = []
        for message in page.items:
            key = (message.chat_id, message.message_id)
            if key in seen:
                continue
            seen.add(key)
            new_messages.append(message)
            scanned += 1
            if not message.is_outgoing:
                return message.message_id
            if scanned >= _LATEST_REPLY_SCAN_LIMIT:
                break
        if not page.items or page.next_cursor is None:
            break
        if not new_messages or page.next_cursor == cursor:
            break
        cursor = page.next_cursor
    raise ValueError("no incoming message was found within the bounded reply history scan")


def _resolve_chat_query(query: str, candidates: tuple[Chat, ...]) -> tuple[str, tuple[Chat, ...]]:
    query_key = _normalize_chat_key(query)
    if not query_key:
        raise ValueError("chat_query must not be empty")
    if unicodedata.normalize("NFKC", query).strip().startswith("@"):
        usernames = tuple(chat for chat in candidates if _normalize_chat_key(chat.username or "") == query_key)
        if not usernames:
            return "not_found", ()
        return ("ok" if len(usernames) == 1 else "ambiguous"), usernames

    exact = tuple(
        candidate
        for candidate in candidates
        if query_key
        in {
            _normalize_chat_key(candidate.title),
            _normalize_chat_key(candidate.username or ""),
        }
    )
    if len(exact) == 1:
        return "ok", exact
    if len(exact) > 1:
        return "ambiguous", exact

    if len(query_key) < 2:
        return "not_found", ()

    partial = tuple(
        candidate
        for candidate in candidates
        if any(
            query_key in candidate_key
            for candidate_key in (
                _normalize_chat_key(candidate.title),
                _normalize_chat_key(candidate.username or ""),
            )
            if candidate_key
        )
    )
    if len(partial) == 1:
        return "ok", partial
    if len(partial) > 1:
        return "ambiguous", partial
    return "not_found", ()


def _aggregate_history(
    adapter: TelegramAdapter,
    chat_id: str,
    *,
    limit: int,
    before_message_id: str | None,
    date_from: int | None = None,
    date_to: int | None = None,
    filename: str | None = None,
) -> dict[str, object]:
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100")
    for bound in (date_from,date_to):
        if bound is not None and (type(bound) is not int or not 0 <= bound <= 2147483647):
            raise ValueError('dates must be Unix timestamps')
    if date_from is not None and date_to is not None and date_from >= date_to:
        raise ValueError('date_from must precede date_to')
    items = []
    seen: set[tuple[str, str]] = set()
    cursor = before_message_id
    complete = False
    for _ in range(_MAX_HISTORY_PAGES):
        page_size = 100 if filename else limit - len(items)
        page = adapter.get_messages(chat_id, limit=page_size, before_message_id=cursor)
        new_items = []
        lower_reached = False
        for item in page.items:
            key = (item.chat_id, item.message_id)
            if key not in seen:
                seen.add(key)
                new_items.append(item)
                if filename and not any(
                    filename in unicodedata.normalize("NFKC", attachment.file_name).casefold()
                    for attachment in item.attachments
                ):
                    continue
                if date_from is not None or date_to is not None:
                    timestamp = datetime.fromisoformat(item.date).timestamp()
                    if date_from is not None and timestamp < date_from:
                        lower_reached = True
                        continue
                    if date_to is not None and timestamp >= date_to:
                        continue
                items.append(item)
                if len(items) == limit:
                    break
        if lower_reached:
            cursor = None
            complete = True
            break
        if len(items) == limit:
            # Filename filtering can fill the result before the end of a TDLib page.
            cursor = items[-1].message_id if filename else page.next_cursor
            complete = True
            break
        if not page.items or page.next_cursor is None:
            cursor = None
            complete = True
            break
        if not new_items or page.next_cursor == cursor:
            cursor = page.next_cursor
            break
        cursor = page.next_cursor
    return {
        "items": [item.to_dict() for item in items],
        "next_cursor": cursor,
        "complete": complete,
    }

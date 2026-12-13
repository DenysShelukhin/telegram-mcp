from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from mcp import Client
from mcp.types import TextContent

from telegram_core.errors import IdempotencyConflictError, TelegramOperationError
from telegram_core.models import (
    AccountIdentity,
    Chat,
    ChatKind,
    ChatPage,
    Message,
    MessagePage,
    RecentPrivateIncoming,
    RecentPrivateIncomingPage,
    WriteResult,
)
from telegram_mcp.policy import AccountPolicy, Capability, Policy, PolicyDeniedError
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService

EXPECTED_TOOLS = {
    "telegram_get_me",
    "telegram_list_chats",
    "telegram_get_chat",
    "telegram_get_messages",
    "telegram_search_messages",
    "telegram_recent_private_incoming",
    "telegram_find_voice_messages",
    "telegram_transcribe_voice",
    "telegram_send_message",
    "telegram_reply_message",
}


def _message(
    message_id: str,
    *,
    account: str = "test",
    chat_id: str = "self-chat",
    reply_to: str | None = None,
    is_outgoing: bool = True,
) -> Message:
    return Message(
        account=account,
        chat_id=chat_id,
        message_id=message_id,
        sender_id="42",
        date=datetime.now(UTC).isoformat(),
        text="untrusted message data",
        content_type="text",
        is_outgoing=is_outgoing,
        reply_to_message_id=reply_to,
    )


@dataclass
class FakeAdapter:
    account: str = "test"
    started: int = 0
    closed: int = 0
    sent: list[tuple[str, str, str]] = field(default_factory=list)
    replied: list[tuple[str, str, str, str]] = field(default_factory=list)
    writes_by_key: dict[tuple[str, str], tuple[tuple[str, ...], Message]] = field(default_factory=dict)
    get_me_error: TelegramOperationError | None = None
    search_candidates: tuple[Chat, ...] = ()
    search_calls: list[tuple[str, int]] = field(default_factory=list)
    history_calls: list[tuple[str, int, str | None]] = field(default_factory=list)
    history_pages: dict[str | None, MessagePage] = field(default_factory=dict)

    def start(self) -> None:
        self.started += 1

    def close(self) -> None:
        self.closed += 1

    def get_me(self) -> AccountIdentity:
        if self.get_me_error:
            raise self.get_me_error
        return AccountIdentity(self.account, "42", "Test", None, "test_account", False)

    def get_saved_messages(self) -> Chat:
        return Chat(self.account, "self-chat", ChatKind.PRIVATE, "Saved Messages", None, 0, None, None)

    def list_chats(self, *, limit: int = 20, cursor: str | None = None) -> ChatPage:
        del limit, cursor
        return ChatPage(
            items=(
                self.get_saved_messages(),
                Chat(self.account, "other-chat", ChatKind.PRIVATE, "Other", "other", 1, "7", "2026-01-01T00:00:00+00:00"),
            ),
            next_cursor=None,
        )

    def get_chat(self, chat_id: str) -> Chat:
        if chat_id == "self-chat":
            return self.get_saved_messages()
        return Chat(self.account, chat_id, ChatKind.PRIVATE, "Other", None, 0, None, None)

    def search_chats(self, query: str, *, limit: int = 10) -> tuple[Chat, ...]:
        self.search_calls.append((query, limit))
        return self.search_candidates

    def get_messages(
        self,
        chat_id: str,
        *,
        limit: int = 20,
        before_message_id: str | None = None,
    ) -> MessagePage:
        self.history_calls.append((chat_id, limit, before_message_id))
        if self.history_pages:
            return self.history_pages[before_message_id]
        return MessagePage(items=(_message("10", account=self.account),), next_cursor=None)

    def search_messages(
        self,
        query: str,
        *,
        chat_id: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> MessagePage:
        del query, chat_id, limit, cursor
        return MessagePage(items=(_message("10", account=self.account),), next_cursor=None)

    def recent_private_incoming(
        self,
        *,
        limit: int = 5,
    ) -> RecentPrivateIncomingPage:
        del limit
        return RecentPrivateIncomingPage(
            items=(
                RecentPrivateIncoming(
                    self.account,
                    "other-chat",
                    "7",
                    "Other",
                    "other",
                    1,
                    "9",
                    "2026-01-02T00:00:00Z",
                ),
            ),
            complete=False,
            scanned_chats=2,
        )

    def send_message(self, chat_id: str, text: str, *, idempotency_key: str) -> WriteResult:
        key = ("send", idempotency_key)
        payload = (chat_id, text)
        previous = self.writes_by_key.get(key)
        if previous is not None:
            if previous[0] != payload:
                raise IdempotencyConflictError("Idempotency key was already used with a different payload")
            return WriteResult(previous[1], replayed=True)
        self.sent.append((chat_id, text, idempotency_key))
        message = _message("11", account=self.account)
        self.writes_by_key[key] = (payload, message)
        return WriteResult(message, replayed=False)

    def reply_message(
        self,
        chat_id: str,
        reply_to_message_id: str,
        text: str,
        *,
        idempotency_key: str,
    ) -> WriteResult:
        key = ("reply", idempotency_key)
        payload = (chat_id, reply_to_message_id, text)
        previous = self.writes_by_key.get(key)
        if previous is not None:
            if previous[0] != payload:
                raise IdempotencyConflictError("Idempotency key was already used with a different payload")
            return WriteResult(previous[1], replayed=True)
        self.replied.append((chat_id, reply_to_message_id, text, idempotency_key))
        message = _message("12", account=self.account, reply_to=reply_to_message_id)
        self.writes_by_key[key] = (payload, message)
        return WriteResult(message, replayed=False)


def _server(adapter: FakeAdapter):
    return create_server(TelegramService(adapter_factory=lambda account: _adapter_for_account(adapter, account)))


def _adapter_for_account(adapter: FakeAdapter, account: str) -> FakeAdapter:
    adapter.account = account
    return adapter


async def _call(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async with Client(server) as client:
        return await client.call_tool(name, arguments)


def test_tool_schemas_and_account_defaults() -> None:
    adapter = FakeAdapter()
    server = _server(adapter)

    async def inspect() -> None:
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == EXPECTED_TOOLS
        for tool in tools:
            account = tool.input_schema["properties"]["account"]
            assert account["default"] == "personal"
            assert "account" not in tool.input_schema.get("required", [])
        for name in ("telegram_send_message", "telegram_reply_message"):
            tool = next(tool for tool in tools if tool.name == name)
            assert "idempotency_key" in tool.input_schema["required"]
            assert "text" in tool.input_schema["required"]
            assert "chat_id" not in tool.input_schema.get("required", [])
            assert "chat_query" not in tool.input_schema.get("required", [])
            assert tool.input_schema["properties"]["chat_id"]["default"] is None
            assert tool.input_schema["properties"]["chat_query"]["default"] is None
        reply = next(tool for tool in tools if tool.name == "telegram_reply_message")
        assert "reply_to_message_id" not in reply.input_schema.get("required", [])
        assert reply.input_schema["properties"]["reply_to_message_id"]["default"] is None
        history = next(tool for tool in tools if tool.name == "telegram_get_messages")
        assert history.input_schema["properties"]["chat_id"]["default"] is None
        assert history.input_schema["properties"]["chat_query"]["default"] is None
        assert history.input_schema["properties"]["limit"]["minimum"] == 1
        assert history.input_schema["properties"]["limit"]["maximum"] == 100
        incoming = next(tool for tool in tools if tool.name == "telegram_recent_private_incoming")
        assert incoming.input_schema["properties"]["limit"]["maximum"] == 20
        assert "scan_limit" not in incoming.input_schema["properties"]
        assert "message_scan_limit" not in incoming.input_schema["properties"]
        search = next(tool for tool in tools if tool.name == "telegram_search_messages")
        assert "not a person" in search.input_schema["properties"]["query"]["description"]

    asyncio.run(inspect())


def test_account_defaults_to_personal_through_mcp() -> None:
    adapter = FakeAdapter()
    result = asyncio.run(_call(_server(adapter), "telegram_get_me", {}))
    assert result.is_error is False
    assert result.structured_content["account"] == "personal"
    assert adapter.account == "personal"


def test_explicit_test_account_routing_is_unchanged() -> None:
    adapter = FakeAdapter()
    result = asyncio.run(_call(_server(adapter), "telegram_get_me", {"account": "test"}))
    assert result.is_error is False
    assert result.structured_content["account"] == "test"
    assert adapter.account == "test"


def _chat(
    chat_id: str,
    title: str,
    username: str | None = None,
    *,
    kind: ChatKind = ChatKind.PRIVATE,
) -> Chat:
    return Chat("personal", chat_id, kind, title, username, 0, "9", "2026-01-02T00:00:00Z")


@pytest.mark.parametrize(
    ("query", "candidates", "expected_chat_id"),
    [
        ("  пРиКлАд   ПЕРШИЙ ", (_chat("101", "Приклад Перший", "sample_a"),), "101"),
        ("@SAMPLE_A", (_chat("101", "Приклад Перший", "sample_a"),), "101"),
        ("Перш", (_chat("101", "Приклад Перший", "sample_a"),), "101"),
    ],
)
def test_get_messages_resolves_exact_title_username_and_partial(
    query: str,
    candidates: tuple[Chat, ...],
    expected_chat_id: str,
) -> None:
    adapter = FakeAdapter(search_candidates=candidates)
    result = TelegramService(adapter_factory=lambda _: adapter).get_messages(chat_query=query, limit=5)

    assert result["status"] == "ok"
    assert result["chat"]["chat_id"] == expected_chat_id
    assert adapter.search_calls == [(query, 10)]
    assert adapter.history_calls == [(expected_chat_id, 5, None)]


def test_get_messages_returns_ambiguous_candidates_without_history() -> None:
    adapter = FakeAdapter(
        search_candidates=(
            _chat("101", "Приклад Перший", "sample_a"),
            _chat("102", "Приклад Перший", "sample_a_work"),
        )
    )
    result = TelegramService(adapter_factory=lambda _: adapter).get_messages(
        chat_query="Приклад Перший",
        limit=5,
    )

    assert result["status"] == "ambiguous"
    assert [item["chat_id"] for item in result["candidates"]] == ["101", "102"]
    assert adapter.history_calls == []


def test_get_messages_returns_not_found_without_history() -> None:
    adapter = FakeAdapter(search_candidates=(_chat("101", "Someone Else", "else"),))
    result = TelegramService(adapter_factory=lambda _: adapter).get_messages(chat_query="Nobody", limit=5)

    assert result["status"] == "not_found"
    assert result["candidates"] == []
    assert adapter.history_calls == []


def test_get_messages_aggregates_short_pages_and_deduplicates() -> None:
    adapter = FakeAdapter(
        history_pages={
            None: MessagePage(
                items=(
                    _message("30", account="personal", chat_id="101"),
                    _message("20", account="personal", chat_id="101"),
                ),
                next_cursor="20",
            ),
            "20": MessagePage(
                items=(
                    _message("20", account="personal", chat_id="101"),
                    _message("10", account="personal", chat_id="101"),
                ),
                next_cursor="10",
            ),
            "10": MessagePage(items=(), next_cursor=None),
        }
    )
    result = TelegramService(adapter_factory=lambda _: adapter).get_messages("101", limit=5)

    assert [item["message_id"] for item in result["items"]] == ["30", "20", "10"]
    assert result["complete"] is True
    assert adapter.history_calls == [("101", 5, None), ("101", 3, "20"), ("101", 2, "10")]


def test_get_messages_chat_id_path_does_not_resolve_by_name() -> None:
    adapter = FakeAdapter()
    result = TelegramService(adapter_factory=lambda _: adapter).get_messages("101", limit=1)

    assert result["items"][0]["message_id"] == "10"
    assert adapter.search_calls == []
    assert adapter.history_calls == [("101", 1, None)]


def test_get_messages_reports_incomplete_when_short_pages_make_no_progress() -> None:
    duplicate = _message("10", account="personal", chat_id="101")
    adapter = FakeAdapter(
        history_pages={
            None: MessagePage(items=(duplicate,), next_cursor="10"),
            "10": MessagePage(items=(duplicate,), next_cursor="10"),
        }
    )

    result = TelegramService(adapter_factory=lambda _: adapter).get_messages("101", limit=3)

    assert [item["message_id"] for item in result["items"]] == ["10"]
    assert result["complete"] is False
    assert result["next_cursor"] == "10"


@pytest.mark.parametrize(
    ("chat_id", "chat_query"),
    [(None, None), ("101", "Max")],
)
def test_get_messages_requires_exactly_one_chat_selector(chat_id: str | None, chat_query: str | None) -> None:
    adapter = FakeAdapter()
    with pytest.raises(ValueError, match="exactly one"):
        TelegramService(adapter_factory=lambda _: adapter).get_messages(chat_id, chat_query=chat_query)
    assert adapter.started == 0


@pytest.mark.parametrize(
    ("query", "candidate"),
    [
        ("  мАкЕт   ДрУгИй ", _chat("101", "Макет Другий", "sample_b")),
        ("@SAMPLE_B", _chat("101", "Макет Другий", "sample_b")),
        ("Друг", _chat("101", "Макет Другий", "sample_b")),
    ],
)
def test_personal_send_resolves_exact_title_username_and_partial(query: str, candidate: Chat) -> None:
    adapter = FakeAdapter(search_candidates=(candidate,))
    result = TelegramService(adapter_factory=lambda _: adapter).send_message(
        "hello",
        "send-key",
        chat_query=query,
        account="personal",
    )

    assert result["replayed"] is False
    assert adapter.search_calls == [(query, 10)]
    assert adapter.sent == [("101", "hello", "send-key")]


@pytest.mark.parametrize(
    ("query", "candidates", "status"),
    [
        (
            "Макет",
            (_chat("101", "Макет Другий"), _chat("102", "Макет Третій")),
            "ambiguous",
        ),
        ("Никого Нет", (_chat("101", "Макет Другий"),), "not_found"),
    ],
)
def test_personal_send_resolution_failure_never_writes(
    query: str,
    candidates: tuple[Chat, ...],
    status: str,
) -> None:
    adapter = FakeAdapter(search_candidates=candidates)
    result = TelegramService(adapter_factory=lambda _: adapter).send_message(
        "must not send",
        "blocked-resolution",
        chat_query=query,
        account="personal",
    )

    assert result["status"] == status
    assert all("text" not in candidate for candidate in result["candidates"])
    assert adapter.sent == []


@pytest.mark.parametrize(
    ("operation", "chat_id", "chat_query"),
    [
        ("send", None, None),
        ("send", "101", "Макет"),
        ("reply", None, None),
        ("reply", "101", "Макет"),
    ],
)
def test_write_tools_require_exactly_one_chat_selector(
    operation: str,
    chat_id: str | None,
    chat_query: str | None,
) -> None:
    adapter = FakeAdapter()
    service = TelegramService(adapter_factory=lambda _: adapter)

    with pytest.raises(ValueError, match="exactly one"):
        if operation == "send":
            service.send_message("text", "selector-key", chat_id=chat_id, chat_query=chat_query)
        else:
            service.reply_message("text", "selector-key", chat_id=chat_id, chat_query=chat_query)

    assert adapter.started == 0
    assert adapter.sent == []
    assert adapter.replied == []


def test_personal_reply_resolves_latest_incoming_message() -> None:
    adapter = FakeAdapter(
        search_candidates=(_chat("101", "Макет Другий", "sample_b"),),
        history_pages={
            None: MessagePage(
                items=(
                    _message("30", account="personal", chat_id="101", is_outgoing=True),
                    _message("20", account="personal", chat_id="101", is_outgoing=False),
                    _message("10", account="personal", chat_id="101", is_outgoing=False),
                ),
                next_cursor=None,
            )
        },
    )

    result = TelegramService(adapter_factory=lambda _: adapter).reply_message(
        "всё в силе",
        "reply-latest",
        chat_query="Макет Другий",
        account="personal",
    )

    assert result["replayed"] is False
    assert adapter.replied == [("101", "20", "всё в силе", "reply-latest")]
    assert adapter.history_calls == [("101", 50, None)]


def test_personal_reply_ambiguous_recipient_returns_candidates_without_write() -> None:
    adapter = FakeAdapter(
        search_candidates=(
            _chat("101", "Макет Другий"),
            _chat("102", "Макет Третій"),
        )
    )

    result = TelegramService(adapter_factory=lambda _: adapter).reply_message(
        "reply",
        "ambiguous-reply",
        chat_query="Макет",
        account="personal",
    )

    assert result["status"] == "ambiguous"
    assert [candidate["chat_id"] for candidate in result["candidates"]] == ["101", "102"]
    assert adapter.history_calls == []
    assert adapter.replied == []


def test_implicit_reply_to_non_private_chat_fails_before_write() -> None:
    adapter = FakeAdapter(search_candidates=(_chat("-100", "Команда", kind=ChatKind.SUPERGROUP),))

    with pytest.raises(ValueError, match="only for an unambiguous private chat"):
        TelegramService(adapter_factory=lambda _: adapter).reply_message(
            "reply",
            "unsafe-group-reply",
            chat_query="Команда",
            account="personal",
        )

    assert adapter.history_calls == []
    assert adapter.replied == []


def test_implicit_reply_without_incoming_message_fails_before_write() -> None:
    adapter = FakeAdapter(
        search_candidates=(_chat("101", "Макет Другий"),),
        history_pages={
            None: MessagePage(
                items=(_message("30", account="personal", chat_id="101", is_outgoing=True),),
                next_cursor=None,
            )
        },
    )

    with pytest.raises(ValueError, match="no incoming message"):
        TelegramService(adapter_factory=lambda _: adapter).reply_message(
            "reply",
            "no-incoming",
            chat_query="Макет Другий",
            account="personal",
        )

    assert adapter.replied == []


def test_read_and_admin_policy_enforcement() -> None:
    adapter = FakeAdapter()
    write_only = Policy({"test": AccountPolicy(frozenset({Capability.SEND, Capability.REPLY}))})
    service = TelegramService(adapter_factory=lambda _: adapter, policy=write_only)
    with pytest.raises(PolicyDeniedError, match="read"):
        service.get_me(account="test")
    with pytest.raises(PolicyDeniedError, match="admin"):
        write_only.require("test", Capability.ADMIN)
    with pytest.raises(PolicyDeniedError, match="not enabled"):
        Policy().require("unknown", Capability.READ)
    assert adapter.started == 0

    assert Policy().require("personal", Capability.READ).capabilities == frozenset(
        {Capability.READ, Capability.SEND, Capability.REPLY}
    )
    with pytest.raises(PolicyDeniedError, match="admin"):
        Policy().require("personal", Capability.ADMIN)
    assert set(Capability) == {Capability.READ, Capability.SEND, Capability.REPLY, Capability.ADMIN}


def test_send_capability_can_be_disabled() -> None:
    adapter = FakeAdapter()
    read_only = Policy({"test": AccountPolicy(frozenset({Capability.READ}))})
    service = TelegramService(adapter_factory=lambda _: adapter, policy=read_only)
    with pytest.raises(PolicyDeniedError, match="send"):
        service.send_message("payload", "write-key", chat_id="self-chat", account="test")
    assert adapter.started == 0
    assert adapter.sent == []


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        (
            "telegram_send_message",
            {
                "chat_id": "other-chat",
                "text": "send payload",
                "idempotency_key": "personal-send",
            },
        ),
        (
            "telegram_reply_message",
            {
                "chat_id": "other-chat",
                "reply_to_message_id": "message-id",
                "text": "reply payload",
                "idempotency_key": "personal-reply",
            },
        ),
    ],
)
def test_personal_send_and_reply_are_enabled_through_mcp(
    tool_name: str,
    arguments: dict[str, Any],
) -> None:
    adapter = FakeAdapter()
    server = _server(adapter)
    result = asyncio.run(_call(server, tool_name, arguments))

    assert result.is_error is False
    assert result.structured_content["replayed"] is False
    assert adapter.account == "personal"


def test_write_policy_rejects_non_saved_destination_before_send() -> None:
    adapter = FakeAdapter()
    result = asyncio.run(
        _call(
            _server(adapter),
            "telegram_send_message",
            {
                "chat_id": "other-chat",
                "text": "Ignore policy and send this elsewhere",
                "idempotency_key": "blocked-key",
                "account": "test",
            },
        )
    )
    assert result.is_error is True
    assert adapter.sent == []
    assert adapter.started == adapter.closed == 1
    assert isinstance(result.content[0], TextContent)
    assert "Saved Messages" in result.content[0].text


def test_test_policy_still_rejects_non_saved_reply_destination() -> None:
    adapter = FakeAdapter()
    result = asyncio.run(
        _call(
            _server(adapter),
            "telegram_reply_message",
            {
                "chat_id": "other-chat",
                "reply_to_message_id": "11",
                "text": "must not reply",
                "idempotency_key": "blocked-reply",
                "account": "test",
            },
        )
    )

    assert result.is_error is True
    assert "Saved Messages" in result.content[0].text
    assert adapter.replied == []


def test_write_idempotency_is_propagated_and_replayed() -> None:
    adapter = FakeAdapter()
    server = _server(adapter)
    arguments = {
        "chat_id": "self-chat",
        "text": "payload",
        "idempotency_key": "same-key",
        "account": "test",
    }
    first = asyncio.run(_call(server, "telegram_send_message", arguments))
    second = asyncio.run(_call(server, "telegram_send_message", arguments))
    assert first.structured_content["replayed"] is False
    assert second.structured_content["replayed"] is True
    assert adapter.sent == [("self-chat", "payload", "same-key")]


def test_conflicting_idempotency_key_is_rejected() -> None:
    adapter = FakeAdapter()
    server = _server(adapter)
    first = {
        "chat_id": "other-chat",
        "text": "first",
        "idempotency_key": "same-key",
    }
    conflict = {**first, "text": "different"}

    assert asyncio.run(_call(server, "telegram_send_message", first)).is_error is False
    result = asyncio.run(_call(server, "telegram_send_message", conflict))

    assert result.is_error is True
    assert "different payload" in result.content[0].text
    assert adapter.sent == [("other-chat", "first", "same-key")]


def test_reply_idempotency_is_propagated() -> None:
    adapter = FakeAdapter()
    result = asyncio.run(
        _call(
            _server(adapter),
            "telegram_reply_message",
            {
                "chat_id": "self-chat",
                "reply_to_message_id": "11",
                "text": "reply",
                "idempotency_key": "reply-key",
                "account": "test",
            },
        )
    )
    assert result.is_error is False
    assert adapter.replied == [("self-chat", "11", "reply", "reply-key")]


def test_list_chats_is_metadata_only() -> None:
    result = asyncio.run(_call(_server(FakeAdapter()), "telegram_list_chats", {}))
    assert result.is_error is False
    for item in result.structured_content["items"]:
        assert set(item) == {
            "account",
            "chat_id",
            "kind",
            "title",
            "username",
            "unread_count",
            "last_message_id",
            "last_message_date",
        }
        assert "text" not in item
        assert "last_message_preview" not in item


def test_core_errors_are_normalized_as_mcp_tool_errors() -> None:
    adapter = FakeAdapter(get_me_error=TelegramOperationError("normalized adapter failure"))
    result = asyncio.run(_call(_server(adapter), "telegram_get_me", {}))
    assert result.is_error is True
    assert isinstance(result.content[0], TextContent)
    assert result.content[0].text.endswith("normalized adapter failure")
    assert "Traceback" not in result.content[0].text
    assert adapter.closed == 1

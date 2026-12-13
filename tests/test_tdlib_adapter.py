from __future__ import annotations

import json
import logging

import pytest

from telegram_core.config import AccountConfig
from telegram_core.errors import AmbiguousWriteError, IdempotencyConflictError, TelegramOperationError
from telegram_core.models import ChatKind
from telegram_core.tdlib_adapter import TdlibAdapter


class FakeResult:
    def __init__(self, update=None, error_info=None):
        self.update = update
        self.error_info = error_info
        self.error = error_info is not None

    def wait(self, timeout=None, raise_exc=False):
        return None


class FakeClient:
    def __init__(self, send_result, *, final_update=None):
        self.send_result = send_result
        self.final_update = final_update
        self.send_calls = []
        self.handlers = {}

    def add_update_handler(self, handler_type, func):
        self.handlers[handler_type] = func

    def remove_update_handler(self, handler_type, func):
        if self.handlers.get(handler_type) is func:
            del self.handlers[handler_type]

    def call_method(self, method, params=None):
        assert method == "sendMessage"
        self.send_calls.append(params)
        if self.final_update is not None:
            handler = self.handlers[self.final_update["@type"]]
            handler(self.final_update)
        return self.send_result


class FakeSavedMessagesClient:
    def __init__(self, *, current_user_id=42, chat_user_id=42):
        self.current_user_id = current_user_id
        self.chat_user_id = chat_user_id
        self.method_calls = []

    def get_me(self):
        return FakeResult(
            update={
                "id": self.current_user_id,
                "first_name": "Test",
                "last_name": "Account",
                "usernames": {"active_usernames": ["test"]},
            }
        )

    def call_method(self, method, params=None):
        self.method_calls.append((method, params))
        return FakeResult(
            update={
                "id": self.chat_user_id,
                "title": "Test Account",
                "type": {"@type": "chatTypePrivate", "user_id": self.chat_user_id},
                "unread_count": 0,
                "last_message": None,
            }
        )


class FakeHistoryClient:
    def __init__(self, messages):
        self.messages = messages
        self.calls = []

    def get_chat_history(self, **kwargs):
        self.calls.append(kwargs)
        return FakeResult(update={"messages": self.messages})


class FakeReadClient:
    def __init__(self, *, chats, users, main_ids, archive_ids=(), histories=None, chat_search=None):
        self.chats = chats
        self.users = users
        self.main_ids = list(main_ids)
        self.archive_ids = list(archive_ids)
        self.histories = histories or {}
        self.chat_search = chat_search or {}
        self.calls = []

    def get_me(self):
        return FakeResult(
            update={
                "id": 42,
                "first_name": "Owner",
                "last_name": "",
                "usernames": {"active_usernames": ["owner"]},
            }
        )

    def get_chats(self, limit=100, chat_list=None):
        ids = self.archive_ids if chat_list else self.main_ids
        self.calls.append(("get_chats", chat_list, limit))
        return FakeResult(update={"chat_ids": ids[:limit], "total_count": len(ids)})

    def get_chat(self, chat_id):
        self.calls.append(("get_chat", chat_id))
        return FakeResult(update=self.chats[chat_id])

    def get_user(self, user_id):
        self.calls.append(("get_user", user_id))
        return FakeResult(update=self.users[user_id])

    def get_chat_history(self, **kwargs):
        self.calls.append(("get_chat_history", kwargs["chat_id"], kwargs["from_message_id"], kwargs["limit"]))
        messages = self.histories.get((kwargs["chat_id"], kwargs["from_message_id"]), [])
        return FakeResult(update={"messages": messages})

    def call_method(self, method, params=None):
        self.calls.append((method, params))
        return FakeResult(update={"chat_ids": self.chat_search.get(method, [])})


def _raw_private_chat(chat_id, user_id, *, title, last_message=None, unread_count=0):
    return {
        "id": chat_id,
        "title": title,
        "type": {"@type": "chatTypePrivate", "user_id": user_id},
        "unread_count": unread_count,
        "last_message": last_message,
    }


def _raw_user(user_id, first_name, last_name="", username=None, *, user_type="userTypeRegular", is_support=False):
    return {
        "id": user_id,
        "first_name": first_name,
        "last_name": last_name,
        "usernames": {"active_usernames": [username]} if username else None,
        "type": {"@type": user_type},
        "is_support": is_support,
    }


def _raw_private_message(message_id, chat_id, user_id, date, *, outgoing=False, text="private body"):
    return {
        "@type": "message",
        "id": message_id,
        "chat_id": chat_id,
        "date": date,
        "is_outgoing": outgoing,
        "sender_id": {"@type": "messageSenderUser", "user_id": 42 if outgoing else user_id},
        "content": {
            "@type": "messageText",
            "text": {"@type": "formattedText", "text": text, "entities": []},
        },
    }


class FakeAuthClient:
    def __init__(self, state, *, reject_first_code=False, code_info=None, raw_states=None, login_error=False):
        self.state = state
        self.authorization_state = state
        self.reject_first_code = reject_first_code
        self.raw_states = list(raw_states or [])
        self.login_error = login_error
        self.code_info = code_info or {
            "@type": "authenticationCodeInfo",
            "phone_number": "mock-phone-9-9",
            "type": {"@type": "authenticationCodeTypeTelegramMessage", "length": 5},
            "next_type": {"@type": "authenticationCodeTypeSms", "length": 5},
            "timeout": 0,
        }
        self.codes = []
        self.passwords = []
        self.method_calls = []
        self.handlers = []
        self.stopped = False

    def add_update_handler(self, handler_type, func):
        assert handler_type == "updateAuthorizationState"
        self.handlers.append(func)

    def login(self, blocking=False):
        assert blocking is False
        if self.login_error:
            raise RuntimeError("wrapper cannot continue QR state")
        return self.state

    def get_authorization_state(self):
        if self.raw_states:
            return FakeResult(update=self.raw_states.pop(0))
        return FakeResult(
            update={
                "@type": self.state.value,
                "code_info": self.code_info,
            }
        )

    def send_code(self, code):
        self.codes.append(code)
        if self.reject_first_code and len(self.codes) == 1:
            raise RuntimeError("Telegram error: {'code': 400, 'message': 'PHONE_CODE_INVALID'}")
        from telegram.client import AuthorizationState

        self.state = AuthorizationState.READY

    def send_password(self, password):
        self.passwords.append(password)
        from telegram.client import AuthorizationState

        self.state = AuthorizationState.READY

    def call_method(self, method, params=None):
        self.method_calls.append((method, params))
        result = FakeResult()
        result.ok_received = True
        return result

    def stop(self):
        self.stopped = True


class FakeStartClient:
    def __init__(self, connection_states=(), *, emit_message=False):
        self.connection_states = tuple(connection_states)
        self.emit_message = emit_message
        self.handlers = {}
        self.stopped = False

    def add_update_handler(self, handler_type, func):
        self.handlers[handler_type] = func

    def login(self, blocking=False):
        assert blocking is False
        for state in self.connection_states:
            self.handlers["updateConnectionState"](
                {"@type": "updateConnectionState", "state": {"@type": state}}
            )
        if self.emit_message:
            self.handlers["updateNewMessage"](
                {
                    "@type": "updateNewMessage",
                    "message": {
                        "id": 123,
                        "chat_id": 456,
                        "date": 789,
                        "content": {"text": "must-not-be-logged"},
                    },
                }
            )
        from telegram.client import AuthorizationState

        return AuthorizationState.READY

    def stop(self):
        self.stopped = True


def _config(tmp_path) -> AccountConfig:
    return AccountConfig(
        alias="test",
        api_id=1,
        api_hash="unused",
        phone="mock-phone-0-0",
        database_encryption_key="unused",
        state_dir=tmp_path / "state" / "accounts" / "test",
    )


def _raw_message(text="hello"):
    return {
        "@type": "message",
        "id": 222,
        "chat_id": -1001,
        "date": 1_700_000_000,
        "is_outgoing": True,
        "sender_id": {"@type": "messageSenderUser", "user_id": 42},
        "reply_to": {"@type": "messageReplyToMessage", "message_id": 111},
        "content": {
            "@type": "messageText",
            "text": {"@type": "formattedText", "text": text, "entities": []},
        },
    }


def test_normalizes_chat_as_metadata_only_and_message_with_body(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    chat = adapter._normalize_chat(
        {
            "id": -1001,
            "title": "Example",
            "type": {"@type": "chatTypeSupergroup"},
            "usernames": {"active_usernames": ["example"]},
            "unread_count": 3,
            "last_message": _raw_message("login code 12345"),
        }
    )
    message = adapter._normalize_message(_raw_message())

    assert chat.kind is ChatKind.SUPERGROUP
    assert chat.chat_id == "-1001"
    assert chat.last_message_id == "222"
    assert chat.last_message_date == "2023-11-14T22:13:20Z"
    serialized_chat = chat.to_dict()
    assert "last_message_preview" not in serialized_chat
    assert "login code 12345" not in json.dumps(serialized_chat)
    assert message.sender_id == "user:42"
    assert message.reply_to_message_id == "111"
    assert message.text == "hello"


def test_private_chat_title_and_username_come_from_user_metadata(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = FakeReadClient(
        chats={101: _raw_private_chat(101, 7, title="stale title")},
        users={7: _raw_user(7, "Приклад", "Перший", "sample_a")},
        main_ids=[101],
    )

    chat = adapter.get_chat("101")

    assert chat.title == "Приклад Перший"
    assert chat.username == "sample_a"


def test_chat_search_uses_tdlib_title_username_search_not_message_search(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeReadClient(
        chats={101: _raw_private_chat(101, 7, title="stale title")},
        users={7: _raw_user(7, "Приклад", "Перший", "sample_a")},
        main_ids=[101],
        chat_search={"searchChats": [101], "searchChatsOnServer": [101]},
    )
    adapter._client = client

    chats = adapter.search_chats("Приклад", limit=10)

    assert [(chat.title, chat.username) for chat in chats] == [("Приклад Перший", "sample_a")]
    methods = [call[0] for call in client.calls]
    assert methods[:2] == ["searchChats", "searchChatsOnServer"]
    assert "searchMessages" not in methods


def test_recent_private_incoming_orders_and_filters_without_bodies(tmp_path, monkeypatch):
    monkeypatch.setattr("telegram_core.tdlib_adapter._RECENT_PRIVATE_CHAT_SCAN_LIMIT", 10)
    monkeypatch.setattr("telegram_core.tdlib_adapter._RECENT_PRIVATE_MESSAGE_SCAN_LIMIT", 2)
    bob_incoming = _raw_private_message(202, 102, 102, 1_700_000_200, text="bob secret")
    alice_outgoing = _raw_private_message(301, 101, 101, 1_700_000_300, outgoing=True)
    alice_incoming = _raw_private_message(101, 101, 101, 1_700_000_100, text="alice secret")
    carol_outgoing = _raw_private_message(303, 103, 103, 1_700_000_300, outgoing=True)
    carol_older_outgoing = _raw_private_message(302, 103, 103, 1_700_000_200, outgoing=True)
    bot_incoming = _raw_private_message(401, 200, 200, 1_700_000_400, text="bot secret")
    service_incoming = _raw_private_message(501, 777000, 777000, 1_700_000_500, text="service secret")
    self_incoming = _raw_private_message(601, 42, 42, 1_700_000_600, text="self secret")
    group = {
        "id": -1001,
        "title": "Group",
        "type": {"@type": "chatTypeSupergroup"},
        "unread_count": 0,
        "last_message": _raw_private_message(701, -1001, 101, 1_700_000_700),
    }
    chats = {
        101: _raw_private_chat(101, 101, title="Alice stale", last_message=alice_outgoing),
        102: _raw_private_chat(102, 102, title="Bob stale", last_message=bob_incoming, unread_count=2),
        103: _raw_private_chat(103, 103, title="Carol stale", last_message=carol_outgoing),
        200: _raw_private_chat(200, 200, title="Bot", last_message=bot_incoming),
        777000: _raw_private_chat(777000, 777000, title="Telegram", last_message=service_incoming),
        42: _raw_private_chat(42, 42, title="Saved Messages", last_message=self_incoming),
        -1001: group,
    }
    users = {
        101: _raw_user(101, "Alice", username="alice"),
        102: _raw_user(102, "Bob", username="bob"),
        103: _raw_user(103, "Carol", username="carol"),
        200: _raw_user(200, "Bot", username="bot", user_type="userTypeBot"),
        777000: _raw_user(777000, "Telegram", is_support=True),
    }
    client = FakeReadClient(
        chats=chats,
        users=users,
        main_ids=[101, 200, -1001, 42],
        archive_ids=[102, 103, 777000],
        histories={
            (101, 0): [alice_outgoing, alice_incoming],
            (103, 0): [carol_outgoing, carol_older_outgoing],
        },
    )
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = client

    page = adapter.recent_private_incoming(limit=5)

    assert [item.title for item in page.items] == ["Bob", "Alice"]
    assert [item.last_incoming_message_id for item in page.items] == ["202", "101"]
    assert page.items[0].username == "bob"
    assert page.complete is False
    assert page.scanned_chats == 3
    serialized = json.dumps(page.to_dict())
    for secret in ("bob secret", "alice secret", "bot secret", "service secret", "self secret"):
        assert secret not in serialized


def test_recent_private_incoming_stops_before_older_candidates_cannot_improve(tmp_path, monkeypatch):
    monkeypatch.setattr("telegram_core.tdlib_adapter._RECENT_PRIVATE_CHAT_SCAN_LIMIT", 10)
    newest = _raw_private_message(301, 103, 103, 300)
    second = _raw_private_message(201, 102, 102, 200)
    older_outgoing = _raw_private_message(101, 101, 101, 100, outgoing=True)
    chats = {
        101: _raw_private_chat(101, 101, title="Old", last_message=older_outgoing),
        102: _raw_private_chat(102, 102, title="Second", last_message=second),
        103: _raw_private_chat(103, 103, title="Newest", last_message=newest),
    }
    client = FakeReadClient(
        chats=chats,
        users={
            101: _raw_user(101, "Old"),
            102: _raw_user(102, "Second"),
            103: _raw_user(103, "Newest"),
        },
        main_ids=[101, 102, 103],
        histories={(101, 0): [older_outgoing]},
    )
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = client

    page = adapter.recent_private_incoming(limit=2)

    assert [item.title for item in page.items] == ["Newest", "Second"]
    assert page.complete is True
    assert page.scanned_chats == 2
    assert not [call for call in client.calls if call[0] == "get_chat_history"]
    assert ("get_user", 101) not in client.calls


def test_recent_private_incoming_finds_earlier_incoming_after_outgoing_latest(tmp_path, monkeypatch):
    monkeypatch.setattr("telegram_core.tdlib_adapter._RECENT_PRIVATE_CHAT_SCAN_LIMIT", 10)
    latest_outgoing = _raw_private_message(301, 103, 103, 300, outgoing=True)
    earlier_incoming = _raw_private_message(251, 103, 103, 250)
    other_incoming = _raw_private_message(201, 102, 102, 200)
    chats = {
        102: _raw_private_chat(102, 102, title="Other", last_message=other_incoming),
        103: _raw_private_chat(103, 103, title="Winner", last_message=latest_outgoing),
    }
    client = FakeReadClient(
        chats=chats,
        users={102: _raw_user(102, "Other"), 103: _raw_user(103, "Winner")},
        main_ids=[102, 103],
        histories={(103, 0): [latest_outgoing, earlier_incoming]},
    )
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = client

    page = adapter.recent_private_incoming(limit=1)

    assert [item.title for item in page.items] == ["Winner"]
    assert page.items[0].last_incoming_message_id == "251"
    assert page.complete is True
    assert [(call[0], call[1]) for call in client.calls if call[0] == "get_chat_history"] == [
        ("get_chat_history", 103)
    ]
    assert ("get_user", 102) not in client.calls


def test_recent_private_incoming_keeps_incomplete_when_chat_budget_is_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr("telegram_core.tdlib_adapter._RECENT_PRIVATE_CHAT_SCAN_LIMIT", 2)
    messages = {
        chat_id: _raw_private_message(chat_id, chat_id, chat_id, date)
        for chat_id, date in ((101, 100), (102, 200), (103, 300))
    }
    client = FakeReadClient(
        chats={
            chat_id: _raw_private_chat(chat_id, chat_id, title=str(chat_id), last_message=message)
            for chat_id, message in messages.items()
        },
        users={chat_id: _raw_user(chat_id, str(chat_id)) for chat_id in messages},
        main_ids=[103, 102, 101],
    )
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = client

    page = adapter.recent_private_incoming(limit=1)

    assert [item.chat_id for item in page.items] == ["103"]
    assert page.complete is False


def test_saved_messages_is_resolved_from_get_me_and_verified(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeSavedMessagesClient()
    adapter._client = client

    chat = adapter.get_saved_messages()

    assert chat.chat_id == "42"
    assert chat.kind is ChatKind.PRIVATE
    assert client.method_calls == [("createPrivateChat", {"user_id": 42, "force": False})]


def test_saved_messages_rejects_mismatched_private_chat(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = FakeSavedMessagesClient(current_user_id=42, chat_user_id=99)

    with pytest.raises(TelegramOperationError, match="does not match"):
        adapter.get_saved_messages()


def test_send_is_persistent_and_replayed_without_second_telegram_call(tmp_path, caplog):
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeClient(FakeResult(update=_raw_message("sensitive message body")))
    adapter._client = client
    caplog.set_level(logging.INFO)

    first = adapter.send_message("-1001", "sensitive message body", idempotency_key="write-1")
    replay = adapter.send_message("-1001", "sensitive message body", idempotency_key="write-1")

    assert first.replayed is False
    assert replay.replayed is True
    assert replay.message.text == "sensitive message body"
    assert len(client.send_calls) == 1
    assert client.send_calls[0]["options"]["sending_id"] > 0
    assert client.send_calls[0]["input_message_content"]["text"]["text"] == "sensitive message body"
    assert "sensitive message body" not in caplog.text
    assert b"sensitive message body" not in adapter.config.idempotency_db.read_bytes()


def test_reply_passes_explicit_tdlib_reply_object(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeClient(FakeResult(update=_raw_message()))
    adapter._client = client

    adapter.reply_message("-1001", "111", "hello", idempotency_key="reply-1")

    assert client.send_calls[0]["reply_to"] == {
        "@type": "inputMessageReplyToMessage",
        "message_id": 111,
        "quote": None,
        "checklist_task_id": 0,
    }


def test_send_waits_for_final_tdlib_message_before_persisting(tmp_path):
    pending = _raw_message("hello")
    pending["id"] = 1
    pending["sending_state"] = {"@type": "messageSendingStatePending", "sending_id": 123}
    final = _raw_message("hello")
    final["id"] = 5_242_880
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = FakeClient(
        FakeResult(update=pending),
        final_update={
            "@type": "updateMessageSendSucceeded",
            "old_message_id": 1,
            "message": final,
        },
    )

    result = adapter.send_message("-1001", "hello", idempotency_key="wait-final")

    assert result.message.message_id == "5242880"


def test_failed_write_becomes_ambiguous_and_cannot_be_retried(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = FakeClient(FakeResult(error_info={"code": 500, "message": "FAIL"}))

    with pytest.raises(TelegramOperationError):
        adapter.send_message("-1001", "hello", idempotency_key="fail-1")
    with pytest.raises(AmbiguousWriteError):
        adapter.send_message("-1001", "hello", idempotency_key="fail-1")


def test_idempotency_key_cannot_be_reused_for_another_body(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = FakeClient(FakeResult(update=_raw_message()))
    adapter.send_message("-1001", "one", idempotency_key="same")

    with pytest.raises(IdempotencyConflictError):
        adapter.send_message("-1001", "two", idempotency_key="same")


def test_idempotency_replay_persists_across_adapter_recreation(tmp_path):
    config = _config(tmp_path)
    first_client = FakeClient(FakeResult(update=_raw_message("persisted")))
    first_adapter = TdlibAdapter(config)
    first_adapter._client = first_client
    first_adapter.send_message("-1001", "persisted", idempotency_key="restart-key")

    replay_client = FakeClient(FakeResult(update=_raw_message("must not send")))
    replay_adapter = TdlibAdapter(config)
    replay_adapter._client = replay_client
    replay = replay_adapter.send_message("-1001", "persisted", idempotency_key="restart-key")

    assert replay.replayed is True
    assert replay.message.text == "persisted"
    assert replay_client.send_calls == []


def test_idempotency_conflict_persists_across_adapter_recreation(tmp_path):
    config = _config(tmp_path)
    first_adapter = TdlibAdapter(config)
    first_adapter._client = FakeClient(FakeResult(update=_raw_message("first")))
    first_adapter.send_message("-1001", "first", idempotency_key="restart-conflict")

    conflict_client = FakeClient(FakeResult(update=_raw_message("must not send")))
    conflict_adapter = TdlibAdapter(config)
    conflict_adapter._client = conflict_client
    with pytest.raises(IdempotencyConflictError):
        conflict_adapter.send_message("-1001", "different", idempotency_key="restart-conflict")

    assert conflict_client.send_calls == []


@pytest.mark.parametrize("limit", [0, 101])
def test_history_limit_is_bounded(tmp_path, limit):
    adapter = TdlibAdapter(_config(tmp_path))
    with pytest.raises(ValueError):
        adapter.get_messages("1", limit=limit)


def test_history_short_page_keeps_cursor_and_before_cursor_is_exclusive(tmp_path):
    newest = _raw_message("newest")
    newest["id"] = 20
    older = _raw_message("older")
    older["id"] = 10
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeHistoryClient([newest, older])
    adapter._client = client

    page = adapter.get_messages("-1001", limit=20, before_message_id="20")

    assert [item.message_id for item in page.items] == ["10"]
    assert page.next_cursor == "10"
    assert client.calls[0]["limit"] == 21


def test_start_waits_for_connection_ready_and_logs_safe_timing(tmp_path, monkeypatch, caplog):
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeStartClient(
        ("connectionStateConnecting", "connectionStateUpdating", "connectionStateReady"),
        emit_message=True,
    )
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    caplog.set_level(logging.INFO)

    adapter.start()

    assert adapter._client is client
    assert "tdlib_authorization_ready" in caplog.text
    assert "state=connectionStateUpdating" in caplog.text
    assert "tdlib_read_ready" in caplog.text
    assert "tdlib_message_update account=test elapsed_ms=" in caplog.text
    assert "chat_id=" not in caplog.text and "message_id=" not in caplog.text
    assert "must-not-be-logged" not in caplog.text
    assert caplog.text.index("tdlib_read_ready") < caplog.text.index("account_started")
    adapter.close()


def test_start_fails_bounded_when_connection_never_becomes_ready(tmp_path, monkeypatch):
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeStartClient(("connectionStateConnecting", "connectionStateUpdating"))
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    monkeypatch.setattr("telegram_core.tdlib_adapter._READ_READY_TIMEOUT_SECONDS", 0.001)

    with pytest.raises(TelegramOperationError, match="connectionStateReady"):
        adapter.start()

    assert adapter._client is None
    assert client.stopped is True


def test_auth_code_is_visible_and_invalid_code_can_be_reentered(tmp_path, monkeypatch, caplog, capsys):
    from telegram.client import AuthorizationState

    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeAuthClient(AuthorizationState.WAIT_CODE, reject_first_code=True)
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    prompts = []
    codes = iter(["00000", "12345"])

    def visible_input(prompt):
        prompts.append(prompt)
        return next(codes)

    monkeypatch.setattr("builtins.input", visible_input)
    monkeypatch.setattr("getpass.getpass", lambda _prompt: pytest.fail("login code must not use getpass"))
    caplog.set_level(logging.INFO)

    adapter.authorize_interactive()

    assert client.codes == ["00000", "12345"]
    assert all("visible" in prompt for prompt in prompts)
    assert "status=waiting_for_code" in caplog.text
    assert "status=already_authorized" in caplog.text
    assert "00000" not in caplog.text
    assert "12345" not in caplog.text
    output = capsys.readouterr().out
    assert "current delivery: Telegram message" in output
    assert "expected code length: 5" in output
    assert "resend timeout: elapsed" in output
    assert "resend available: now" in output
    assert "next delivery: SMS" in output
    assert "mock-phone-9-9" not in output
    assert client.stopped is True


def test_2fa_password_remains_hidden(tmp_path, monkeypatch):
    from telegram.client import AuthorizationState

    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeAuthClient(AuthorizationState.WAIT_PASSWORD)
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    monkeypatch.setattr("builtins.input", lambda _prompt: pytest.fail("2FA must not use visible input"))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "password" if "hidden" in prompt else pytest.fail(prompt))

    adapter.authorize_interactive()

    assert client.passwords == ["password"]


def test_resend_code_is_explicit_and_uses_tdlib_guarded_method(tmp_path, monkeypatch):
    from telegram.client import AuthorizationState

    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeAuthClient(AuthorizationState.WAIT_CODE)
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    monkeypatch.setattr("builtins.input", lambda _prompt: "12345")

    adapter.authorize_interactive(resend_code=True)

    assert client.method_calls == [
        (
            "resendAuthenticationCode",
            {"reason": {"@type": "resendCodeReasonUserRequest"}},
        )
    ]


def test_resend_code_respects_tdlib_timeout(tmp_path, monkeypatch, capsys):
    from telegram.client import AuthorizationState

    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeAuthClient(
        AuthorizationState.WAIT_CODE,
        code_info={
            "@type": "authenticationCodeInfo",
            "phone_number": "mock-phone-8-8",
            "type": {"@type": "authenticationCodeTypeTelegramMessage", "length": 5},
            "next_type": {"@type": "authenticationCodeTypeCall", "length": 5},
            "timeout": 37,
        },
    )
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    monkeypatch.setattr("builtins.input", lambda _prompt: pytest.fail("must not prompt before timeout"))

    with pytest.raises(TelegramOperationError, match="37 seconds remaining"):
        adapter.authorize_interactive(resend_code=True)

    output = capsys.readouterr().out
    assert "resend timeout: 37 seconds remaining" in output
    assert "next delivery: voice call" in output
    assert "mock-phone-8-8" not in output
    assert client.method_calls == []


def test_qr_auth_requests_tdlib_qr_and_does_not_print_token(tmp_path, monkeypatch, caplog, capsys):
    from telegram.client import AuthorizationState

    qr_link = "tg://login?token=unit-test-secret-token"
    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeAuthClient(
        AuthorizationState.WAIT_CODE,
        raw_states=[
            {"@type": "authorizationStateWaitOtherDeviceConfirmation", "link": qr_link},
            {"@type": "authorizationStateReady"},
        ],
    )
    rendered = []
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    monkeypatch.setattr("telegram_core.tdlib_adapter._render_terminal_qr", rendered.append)
    monkeypatch.setattr("telegram_core.tdlib_adapter.time.sleep", lambda _seconds: None)
    caplog.set_level(logging.INFO)

    adapter.authorize_interactive(qr=True)

    assert client.method_calls == [("requestQrCodeAuthentication", {"other_user_ids": []})]
    assert rendered == [qr_link]
    assert "status=waiting_for_qr_confirmation" in caplog.text
    assert "status=already_authorized" in caplog.text
    output = capsys.readouterr().out
    assert qr_link not in output
    assert "unit-test-secret-token" not in output
    assert qr_link not in caplog.text
    assert "unit-test-secret-token" not in caplog.text
    assert client.stopped is True


def test_qr_auth_keeps_2fa_password_hidden(tmp_path, monkeypatch):
    from telegram.client import AuthorizationState

    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeAuthClient(
        AuthorizationState.WAIT_CODE,
        raw_states=[
            {"@type": "authorizationStateWaitOtherDeviceConfirmation", "link": "tg://login?token=dummy"},
            {"@type": "authorizationStateWaitPassword"},
            {"@type": "authorizationStateReady"},
        ],
    )
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    monkeypatch.setattr("telegram_core.tdlib_adapter._render_terminal_qr", lambda _link: None)
    monkeypatch.setattr("telegram_core.tdlib_adapter.time.sleep", lambda _seconds: None)
    monkeypatch.setattr("builtins.input", lambda _prompt: pytest.fail("QR 2FA must not use visible input"))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "password" if "hidden" in prompt else pytest.fail(prompt))

    adapter.authorize_interactive(qr=True)

    assert client.passwords == ["password"]


def test_qr_auth_resumes_persisted_qr_state_without_new_request(tmp_path, monkeypatch):
    from telegram.client import AuthorizationState

    adapter = TdlibAdapter(_config(tmp_path))
    client = FakeAuthClient(
        AuthorizationState.WAIT_OTHER_DEVICE_CONFIRMATION,
        login_error=True,
        raw_states=[
            {"@type": "authorizationStateWaitOtherDeviceConfirmation", "link": "tg://login?token=resumed"},
            {"@type": "authorizationStateReady"},
        ],
    )
    monkeypatch.setattr(adapter, "_new_client", lambda: client)
    monkeypatch.setattr("telegram_core.tdlib_adapter._render_terminal_qr", lambda _link: None)
    monkeypatch.setattr("telegram_core.tdlib_adapter.time.sleep", lambda _seconds: None)

    adapter.authorize_interactive(qr=True)

    assert client.method_calls == []

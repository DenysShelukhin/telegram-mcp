from __future__ import annotations

import sqlite3

import pytest

from telegram_core.errors import AmbiguousWriteError, IdempotencyConflictError
from telegram_core.idempotency import IdempotencyStore, payload_digest


def test_idempotency_successful_replay_without_body(tmp_path):
    path = tmp_path / "app" / "idempotency.sqlite3"
    store = IdempotencyStore(path)
    digest = payload_digest({"chat_id": "1", "text": "private body"})

    first = store.reserve("test", "send_message", "key-1", digest)
    assert first.is_new is True

    store.succeed(
        "test",
        "send_message",
        "key-1",
        {
            "account": "test",
            "chat_id": "1",
            "message_id": "2",
            "sender_id": "user:3",
            "date": "2026-01-01T00:00:00Z",
            "text": "private body",
            "content_type": "messageText",
            "is_outgoing": True,
            "reply_to_message_id": None,
        },
    )

    replay = store.reserve("test", "send_message", "key-1", digest)
    assert replay.is_new is False
    assert replay.stored_result is not None
    assert replay.stored_result["text"] is None
    assert b"private body" not in path.read_bytes()


def test_same_key_with_different_payload_is_rejected(tmp_path):
    store = IdempotencyStore(tmp_path / "idempotency.sqlite3")
    store.reserve("test", "send_message", "same", payload_digest({"text": "one"}))

    with pytest.raises(IdempotencyConflictError):
        store.reserve("test", "send_message", "same", payload_digest({"text": "two"}))


def test_pending_or_ambiguous_write_is_never_retried(tmp_path):
    store = IdempotencyStore(tmp_path / "idempotency.sqlite3")
    digest = payload_digest({"text": "one"})
    store.reserve("test", "send_message", "same", digest)

    with pytest.raises(AmbiguousWriteError):
        store.reserve("test", "send_message", "same", digest)

    store.mark_ambiguous("test", "send_message", "same")
    with sqlite3.connect(store.path) as connection:
        status = connection.execute("SELECT status FROM write_idempotency").fetchone()[0]
    assert status == "ambiguous"

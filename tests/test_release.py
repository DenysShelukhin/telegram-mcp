from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from telegram_core.errors import AmbiguousWriteError, TelegramOperationError
from telegram_core.files import FileError, verify_file
from telegram_core.models import Attachment, MessagePage
from telegram_core.tdlib_adapter import TdlibAdapter
from telegram_mcp.file_store import FileStore
from telegram_mcp.service import TelegramService
from test_mcp_server import FakeAdapter, _chat, _message
from test_tdlib_adapter import FakeClient, FakeResult, _config, _raw_message


@pytest.mark.parametrize("change", [
    {"sending_state": {"@type": "messageSendingStateFailed"}},
    {"id": 0}, {"chat_id": 99}, {"is_outgoing": False}, {"content": {"@type": "messagePhoto"}},
])
def test_no_false_confirmation(tmp_path, change):
    adapter = TdlibAdapter(_config(tmp_path))
    adapter._client = FakeClient(FakeResult(update={**_raw_message(), **change}))
    with pytest.raises(TelegramOperationError):
        adapter.send_message("-1001", "hello", idempotency_key="test")
    with pytest.raises(AmbiguousWriteError):
        adapter.send_message("-1001", "hello", idempotency_key="test")
    assert len(adapter._client.send_calls) == 1


@pytest.mark.parametrize("query", ["@alex", "Alex Smith"])
def test_recipient_never_matches_shorter_title_or_username(query):
    candidate = _chat("42", "Alex", "alexandra")
    adapter = FakeAdapter(account="personal", search_candidates=(candidate,))
    result = TelegramService(lambda _: adapter).send_message("test", "key", chat_query=query)
    assert result["status"] == "not_found" and not adapter.sent


def test_filename_cursor_and_unicode():
    def document(mid, name):
        attachment = Attachment(mid, "personal", "42", mid, name, "image/webp", 21)
        return replace(_message(mid, account="personal", chat_id="42"), attachments=(attachment,), text=None)

    adapter = FakeAdapter(account="personal", history_pages={
        None: MessagePage((document("3", "other"), document("2", "Файл.webp")), "2"),
        "2": MessagePage((document("1", "файл.webp"),), None),
    })
    service = TelegramService(lambda _: adapter)
    first = service.search_messages("ФАЙЛ", chat_id="42", file_name_only=True, limit=1)
    assert first["items"][0]["message_id"] == first["next_cursor"] == "2"
    second = service.search_messages("ФАЙЛ", chat_id="42", file_name_only=True, cursor="2")
    assert [m["message_id"] for m in second["items"]] == ["1"]
    assert second["complete"]
    with pytest.raises(ValueError):
        service.search_messages("x", file_name_only=True)


def test_rate_limit_redaction(tmp_path):
    adapter = TdlibAdapter(_config(tmp_path))
    error = FakeResult(error_info={"code": 429, "message": "Too Many Requests: retry after 23 private-marker"})
    with pytest.raises(TelegramOperationError, match="retry_after_seconds=23") as caught:
        adapter._await(error, "read")
    assert "private-marker" not in str(caught.value)


def test_file_lease_does_not_block_other_accounts():
    store = FileStore(janitor=False)
    try:
        item = store.put("test", b"a", "a.txt")
        with ThreadPoolExecutor(1) as pool:
            with store.lease("test", item.handle):
                future = pool.submit(store.put, "personal", b"b", "b.txt")
                assert future.result(timeout=1).info.file_name == "b.txt"
                assert item.path.exists()
    finally:
        store.close()


def test_opaque_mime_and_invalid_unicode():
    assert verify_file(b"x", "Файл.PNG", "IMAGE/PNG").mime_type == "image/png"
    with pytest.raises(FileError, match="file_name_invalid"):
        verify_file(b"x", "bad\ud800")



def test_database_connection_closes(tmp_path):
    import sqlite3
    from telegram_core.idempotency import IdempotencyStore

    store = IdempotencyStore(tmp_path / "state" / "writes.db")
    with store._connect() as connection:
        assert connection.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_cancelled_lease_discards_after_last_reader():
    store = FileStore(janitor=False)
    try:
        entry = store.put("test", b"data", "test.txt")
        with pytest.raises(TimeoutError):
            with store.lease("test", entry.handle):
                store.discard("test", entry.handle)
                assert entry.path.exists()
                with pytest.raises(FileError):
                    with store.lease("test", entry.handle):
                        pytest.fail("discarded entry still available")
                raise TimeoutError
        assert not entry.path.exists()
    finally:
        store.close()

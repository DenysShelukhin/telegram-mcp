from __future__ import annotations

import asyncio
import json

import pytest
from mcp import Client

from telegram_core.config import AccountConfig
from telegram_core.errors import TelegramOperationError
from telegram_core.tdlib_adapter import TdlibAdapter
from telegram_core import voice_search
from telegram_mcp.policy import AccountPolicy, Capability, Policy, PolicyDeniedError
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService


class Result:
    error = False
    def __init__(self, update):
        self.update = update
    def wait(self, **kwargs):
        pass


def voice(mid=10, cid=42, date=100, outgoing=False):
    return {"id": mid, "chat_id": cid, "date": date, "sender_id": {"@type": "messageSenderUser", "user_id": 7},
            "is_outgoing": outgoing, "content": {"@type": "messageVoiceNote", "voice_note": {
                "duration": 12, "mime_type": "audio/ogg", "voice": {"id": mid, "size": 123,
                    "remote": {"unique_id": f"remote-{cid}-{mid}"},
                    "local": {"path": "/sensitive/server/path"}}}}}


class SearchClient:
    def __init__(self, pages=None):
        self.pages = pages or {"": {"messages": [], "next_offset": ""}}
        self.calls = []
        self.fail_chat = False
    def call_method(self, method, params):
        self.calls.append((method, params))
        if method == "getChat":
            if self.fail_chat:
                raise TelegramOperationError("sensitive failure details")
            return Result({"id": params["chat_id"], "title": f"Chat {params['chat_id']}"})
        assert method in {"searchMessages", "searchChatMessages"}
        assert params["filter"] == {"@type": "searchMessagesFilterVoiceNote"}
        assert params["query"] == "" and params["limit"] == 100
        offset = params["offset"] if method == "searchMessages" else str(params["from_message_id"] or "")
        page = self.pages[offset]
        if isinstance(page, Exception):
            raise page
        return Result(page)


@pytest.fixture
def make_adapter(tmp_path):
    def make(pages=None, account="personal"):
        adapter = TdlibAdapter(AccountConfig(account, 1, "hash", "mock-phone-0-0", "key", tmp_path / account))
        adapter._client = SearchClient(pages)
        return adapter
    return make


def test_voice_metadata_and_native_request(make_adapter):
    adapter = make_adapter({"": {"messages": [voice()], "next_offset": ""}})
    result = adapter.find_voice_messages()
    assert result["complete"] and result["next_cursor"] is None
    item = result["items"][0]
    assert item == {**adapter._normalize_message(voice()).attachments[0].to_dict(), "chat_title": "Chat 42",
                    "sender_id": "user:7", "date": "1970-01-01T00:01:40Z", "is_outgoing": False,
                    "content_type": "messageVoiceNote", "duration_seconds": 12}
    assert "sensitive" not in json.dumps(result) and "text" not in item
    params = adapter._client.calls[0][1]
    assert params["chat_list"] is None and params["chat_type_filter"] is None


def test_sorting_pagination_restart_and_changed_limit(make_adapter):
    messages = [voice(1, 42, 100), voice(2, 43, 100), voice(3, 42, 101)]
    pages = {"": {"messages": messages, "next_offset": "older"},
             "older": {"messages": [voice(1, 42, 100), voice(4, -100, 99)], "next_offset": ""}}
    result = make_adapter(pages).find_voice_messages(limit=1)
    found = list(result["items"])
    for _ in range(5):
        # Every continuation is a fresh adapter with no in-memory cursor state.
        result = make_adapter(pages).find_voice_messages(limit=2, cursor=result["next_cursor"])
        found += result["items"]
        if result["complete"]:
            break
    assert result["complete"]
    assert [m["message_id"] for m in found] == ["3", "2", "1", "4"]
    assert len({(m["chat_id"], m["message_id"]) for m in found}) == 4


def test_short_empty_pages_with_continuation_are_not_exhaustion(make_adapter):
    pages = {"": {"messages": [], "next_offset": "second"},
             "second": {"messages": [voice()], "next_offset": "third"},
             "third": {"messages": [], "next_offset": ""}}
    result = make_adapter(pages).find_voice_messages()
    assert result["complete"] and len(result["items"]) == 1 and result["search_requests"] == 3


@pytest.mark.parametrize("chat_id", [None, "42"])
def test_dates_and_incoming(make_adapter, chat_id):
    messages = [voice(i, date=i, outgoing=i == 101) for i in [102, 101, 100, 99]]
    adapter = make_adapter({"": {"messages": messages, "next_offset": "", "next_from_message_id": 0}})
    result = adapter.find_voice_messages(chat_id=chat_id, date_from=100, date_to=102, incoming_only=True)
    assert [m["message_id"] for m in result["items"]] == ["100"]
    params = adapter._client.calls[0][1]
    if chat_id is None:
        assert params["min_date"] == 0 and params["max_date"] == 0
    else:
        assert params["chat_id"] == 42 and params["from_message_id"] == 0


def test_chat_pagination(make_adapter):
    pages = {"": {"messages": [voice(3, date=103), voice(2, date=102)], "next_from_message_id": 2},
             "2": {"messages": [voice(2, date=102), voice(1, date=101)], "next_from_message_id": 0}}
    page = make_adapter(pages).find_voice_messages(limit=1, chat_id="42")
    found = page["items"][:]
    for _ in range(5):
        page = make_adapter(pages).find_voice_messages(limit=1, chat_id="42", cursor=page["next_cursor"])
        found += page["items"]
        if page["complete"]:
            break
    assert [m["message_id"] for m in found] == ["3", "2", "1"] and page["complete"]


def test_scope_and_account_isolation(make_adapter):
    a = make_adapter({"": {"messages": [voice()], "next_offset": ""}})
    cursor = a.find_voice_messages(limit=1)["next_cursor"]
    for changes in [{"incoming_only": True}, {"chat_id": "42"}, {"date_from": 1}, {"date_to": 200}]:
        with pytest.raises(ValueError, match="scope_mismatch"):
            a.find_voice_messages(cursor=cursor, **changes)
    b = make_adapter(account="test")
    with pytest.raises(ValueError, match="scope_mismatch"):
        b.find_voice_messages(cursor=cursor)
    assert a._normalize_message(voice()).attachments[0].attachment_id != b._normalize_message(voice()).attachments[0].attachment_id


@pytest.mark.parametrize("options", [{"limit": 0}, {"limit": 101}, {"date_from": -1}, {"date_to": 2147483648},
    {"date_from": 100, "date_to": 100}, {"date_from": True}, {"chat_id": "0"}, {"chat_id": "1.2"},
    {"cursor": "invalid"}, {"cursor": "A" * 8193}])
def test_invalid_parameters(make_adapter, options):
    adapter = make_adapter()
    with pytest.raises(ValueError):
        adapter.find_voice_messages(**options)
    assert not adapter._client.calls


def test_empty(make_adapter):
    assert make_adapter().find_voice_messages()["complete"]


@pytest.mark.parametrize("partial", [False, True])
def test_error_preserves_retry_and_redacts(make_adapter, partial):
    failure = TelegramOperationError("timeout or API error with secret details")
    pages = {"": {"messages": [voice()], "next_offset": "failed"}, "failed": failure} if partial else {"": failure}
    result = make_adapter(pages).find_voice_messages()
    assert not result["complete"] and result["next_cursor"] and result["reason"] == "tdlib_search_error"
    assert len(result["items"]) == int(partial) and "secret" not in json.dumps(result)
    offset, _ = voice_search._decode(result["next_cursor"], ["personal", None, None, None, False])
    assert offset == ("failed" if partial else "")


def test_chat_error_does_not_skip_message(make_adapter):
    adapter = make_adapter({"": {"messages": [voice()], "next_offset": ""}})
    adapter._client.fail_chat = True
    result = adapter.find_voice_messages()
    assert result["reason"] == "tdlib_chat_error" and not result["complete"]
    adapter._client.fail_chat = False
    assert len(adapter.find_voice_messages(cursor=result["next_cursor"])["items"]) == 1


def test_budgets_stalled_cursor_and_title_cache(make_adapter, monkeypatch):
    monkeypatch.setattr(voice_search, "MAX_SEARCH_REQUESTS", 2)
    pages = {"": {"messages": [voice(outgoing=True)], "next_offset": "a"},
             "a": {"messages": [], "next_offset": "b"}}
    result = make_adapter(pages).find_voice_messages(incoming_only=True)
    assert result["reason"] == "search_budget" and result["next_cursor"] and not result["complete"]
    pages["a"]["next_offset"] = "a"
    assert make_adapter(pages).find_voice_messages(incoming_only=True)["reason"] == "pagination_stalled"
    adapter = make_adapter({"": {"messages": [voice(2), voice(1)], "next_offset": ""}})
    assert adapter.find_voice_messages()["chat_requests"] == 1
    monkeypatch.setattr(voice_search, "MAX_CHAT_REQUESTS", 1)
    adapter = make_adapter({"": {"messages": [voice(2, 43, 101), voice(1)], "next_offset": ""}})
    result = adapter.find_voice_messages()
    assert result["reason"] == "chat_budget" and len(result["items"]) == 1
    resumed = adapter.find_voice_messages(cursor=result["next_cursor"])
    assert [i["message_id"] for i in resumed["items"]] == ["1"]


def test_time_budget(make_adapter, monkeypatch):
    monkeypatch.setattr(voice_search, "SEARCH_SECONDS", -1)
    result = make_adapter().find_voice_messages()
    assert result["reason"] == "time_budget" and not result["complete"] and result["search_requests"] == 0


def test_attachment_download_compatibility(make_adapter, tmp_path):
    adapter = make_adapter({"": {"messages": [voice()], "next_offset": ""}})
    item = adapter.find_voice_messages()["items"][0]
    data = b"x" * 123
    adapter.config.tdlib_dir.mkdir()
    path = adapter.config.tdlib_dir / "voice.ogg"
    path.write_bytes(data)
    def call(method, params):
        if method == "getMessage":
            return Result(voice())
        if method == "downloadFile":
            return Result({"id": 10, "local": {"is_downloading_completed": True, "path": str(path)}})
        assert method in {"cancelDownloadFile", "deleteFile"}
        return Result({"@type": "ok"})
    adapter._client.call_method = call
    info, downloaded = adapter.download_attachment(item["chat_id"], item["message_id"], item["attachment_id"])
    assert downloaded == data and info.mime_type == "audio/ogg"


def test_mcp_tool_service_lifecycle_and_policy(make_adapter):
    adapter = make_adapter({"": {"messages": [voice()], "next_offset": ""}})
    lifecycle = []
    adapter.start = lambda: lifecycle.append("start")
    adapter.close = lambda: lifecycle.append("close")
    service = TelegramService(lambda account: adapter)
    async def run():
        async with Client(create_server(service)) as client:
            tool = next(t for t in (await client.list_tools()).tools if t.name == "telegram_find_voice_messages")
            assert tool.annotations.read_only_hint
            assert tool.input_schema["properties"]["limit"]["default"] == 10
            result = await client.call_tool("telegram_find_voice_messages", {})
            assert not result.is_error and result.structured_content["items"][0]["account"] == "personal"
            bad = await client.call_tool("telegram_find_voice_messages", {"limit": 101})
            assert bad.is_error
    asyncio.run(run())
    assert lifecycle == ["start", "close"]
    denied = TelegramService(lambda account: pytest.fail("must not construct adapter"),
        Policy({"personal": AccountPolicy(frozenset())}))
    with pytest.raises(PolicyDeniedError):
        denied.find_voice_messages()


def test_real_wait_timeout_is_partial(make_adapter):
    adapter = make_adapter()
    class TimeoutResult:
        def wait(self, **kwargs):
            raise TimeoutError("private diagnostic")
    adapter._client.call_method = lambda *args, **kwargs: TimeoutResult()
    page = adapter.find_voice_messages()
    assert page["reason"] == "tdlib_search_error" and not page["complete"]
    assert "private" not in json.dumps(page)


@pytest.mark.parametrize("raw", [{}, {"messages": []}, {"messages": "bad", "next_offset": ""}])
def test_malformed_responses_never_claim_complete(make_adapter, raw):
    adapter = make_adapter({"": raw})
    with pytest.raises(TelegramOperationError, match="invalid_response"):
        adapter.find_voice_messages()


def test_global_lower_date_bound_stops_without_scanning_older_pages(make_adapter):
    pages = {"": {"messages": [voice(2, date=101), voice(1, date=99)], "next_offset": "older"}}
    result = make_adapter(pages).find_voice_messages(date_from=100)
    assert result["complete"] and result["search_requests"] == 1
    assert [i["message_id"] for i in result["items"]] == ["2"]


def test_sequential_synthetic_voice_downloads(make_adapter):
    adapter = make_adapter()
    data = b"OggS" + bytes(119)  # Opaque synthetic audio transport; not a decoder test.
    adapter.config.tdlib_dir.mkdir()
    def call(method, params):
        if method == "getMessage":
            return Result(voice(params["message_id"]))
        if method == "downloadFile":
            path = adapter.config.tdlib_dir / "synthetic.ogg"
            path.write_bytes(data)
            return Result({"id": params["file_id"], "local": {"path": str(path), "is_downloading_completed": True}})
        assert method in {"cancelDownloadFile", "deleteFile"}
        return Result({"@type": "ok"})
    adapter._client.call_method = call
    for mid in [10, 10, 11]:
        attachment = adapter._normalize_message(voice(mid)).attachments[0]
        info, received = adapter.download_attachment("42", str(mid), attachment.attachment_id)
        assert received == data and info.mime_type == "audio/ogg"
        assert not adapter._idempotency.pending_downloads("personal")
    from concurrent.futures import ThreadPoolExecutor
    from telegram_mcp.file_service import FileService
    from telegram_core.files import FileError
    adapter.start = lambda: None
    adapter.close = lambda: None
    files = FileService(TelegramService(lambda account: adapter))
    attachment = adapter._normalize_message(voice(10)).attachments[0]
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: files.download("42", "10", attachment.attachment_id, account="personal"), range(3)))
        assert len({r["file_handle"] for r in results}) == 1
        assert len({r["sha256"] for r in results}) == 1
        with pytest.raises(FileError):
            with files.store.lease("test", results[0]["file_handle"]):
                pytest.fail("cross-account access")
        assert not adapter._idempotency.pending_downloads("personal")
    finally:
        files.store.close()

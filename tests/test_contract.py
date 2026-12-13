"""Offline probes, run via pytest explicitly with PYTHONPATH=/app/tests:/app/src."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from mcp import Client

from telegram_core.errors import TelegramOperationError
from telegram_core.files import MAX_BYTES, FileError, verify_file
from telegram_core.tdlib_adapter import TdlibAdapter
from telegram_mcp import file_service
from telegram_mcp.file_service import FileService
from telegram_mcp.file_store import FileStore
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService
from test_files import NATIVE
from test_file_probe import FakeResponse, fake_connection
from test_mcp_server import FakeAdapter

CASES = {
    "get_me": {}, "list_chats": {}, "get_chat": {"chat_id": "42"},
    "get_messages": {"chat_id": "42"}, "search_messages": {"query": "absent"},
    "find_voice_messages": {}, "recent_private_incoming": {},
    "transcribe_voice": {"chat_id": "42", "message_id": "1"},
    "send_message": {"text": "test", "chat_id": "42", "idempotency_key": "msg"},
    "reply_message": {"text": "test", "chat_id": "42", "idempotency_key": "reply"},
    "upload_file": {"file": NATIVE},
    "send_document": {"file": NATIVE, "idempotency_key": "doc", "chat_id": "42"},
    "download_attachment": {"chat_id": "42", "message_id": "1", "attachment_id": "a"},
    "get_exported_file": {"file_handle": "missing"},
    "file_card": {"file_handle": "missing"},
    "file_bytes": {"file_handle": "missing"},
    "publish_file": {"file_handle": "missing", "file": NATIVE},
}


@pytest.mark.parametrize("name", CASES)
def test_contract(name):
    adapter = FakeAdapter(account="personal")

    async def run():
        async with Client(create_server(TelegramService(lambda _: adapter), files=True)) as client:
            tool = "telegram_" + name
            descriptors = {item.name: item for item in (await client.list_tools()).tools}
            assert set(descriptors) == {"telegram_" + key for key in CASES}
            invalid = [dict(CASES[name], account=value) for value in ("disabled", [], "disabled")]
            if descriptors[tool].input_schema.get("required") or name == "get_messages":
                invalid.append({})
            results = await asyncio.gather(*(client.call_tool(tool, args) for args in invalid))
            for result in results:
                assert result.is_error and result.content[0].type == "text"
                assert "Traceback" not in result.content[0].text
            assert not adapter.started

    asyncio.run(run())


@pytest.mark.parametrize("size", [0, MAX_BYTES - 1, MAX_BYTES, MAX_BYTES + 1])
@pytest.mark.parametrize("declared", [False, True])
def test_input_size(size, declared, monkeypatch):
    headers = {"Content-Length": str(size)} if declared else {}
    connections = fake_connection(monkeypatch, FakeResponse(headers=headers, data=b"x" * size))
    store = FileStore(janitor=False)
    try:
        service = FileService(TelegramService(), store)
        if 0 < size <= MAX_BYTES:
            item = service.upload(NATIVE)
            assert item["size_bytes"] == size
            with store.lease("personal", item["file_handle"]) as (_, data):
                assert len(data) == size
        else:
            expected = "probe_size_mismatch" if declared and size > MAX_BYTES else "file_size_limit"
            with pytest.raises(FileError, match=expected):
                service.upload(NATIVE)
            assert not list(store.root.iterdir())
        assert connections[0].closed
    finally:
        store.close()


def test_interrupted_native(monkeypatch):
    response = FakeResponse()
    connections = fake_connection(monkeypatch, response)
    pieces = iter([b"first part", ConnectionResetError()])

    def read(size):
        part = next(pieces)
        if isinstance(part, Exception):
            raise part
        return part

    response.read1 = read
    store = FileStore(janitor=False)
    try:
        service = FileService(TelegramService(), store)
        with pytest.raises(FileError, match="probe_download_failed"):
            service.upload(NATIVE)
        assert connections[0].closed and not list(store.root.iterdir())
        response.read1 = lambda size: b""
        with pytest.raises(FileError, match="file_size_limit"):
            service.upload(NATIVE)
    finally:
        store.close()


@pytest.mark.parametrize("name", ["є #1 +.txt", "я" * 120, "я" * 121, "noext", "../x", "bad.png"])
def test_opaque(name):
    if len(name.encode()) > 240 or "/" in name:
        with pytest.raises(FileError, match="file_name_invalid"):
            verify_file(b"broken", name)
    else:
        assert verify_file(b"broken", name, "text/plain").mime_type == "text/plain"


def test_duplicate_names_concurrent():
    store = FileStore(janitor=False)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            entries = list(pool.map(lambda i: store.put("test", bytes([i]), "same"), range(12)))
        assert len({e.handle for e in entries}) == 12
        assert [e.path.read_bytes() for e in entries] == [bytes([i]) for i in range(12)]
    finally:
        store.close()


def test_message_bounds():
    adapter = FakeAdapter(account="personal")

    async def run():
        async with Client(create_server(TelegramService(lambda _: adapter))) as client:
            for size in (0, 4096, 4097):
                args = dict(CASES["send_message"], text="я" * size)
                result = await client.call_tool("telegram_send_message", args)
                assert result.is_error == (size != 4096)
            assert len(adapter.sent) == 1

    asyncio.run(run())


def test_flood_and_timeout():
    adapter = SimpleNamespace(config=SimpleNamespace(request_timeout=1))
    result = SimpleNamespace(error=True, error_info={"code": 429, "message": "FLOOD_WAIT_7"},
                             wait=lambda **kw: None)
    with pytest.raises(TelegramOperationError, match="429.*FLOOD_WAIT_7"):
        TdlibAdapter._await(adapter, result, "read")

    def timeout(**kw):
        raise TimeoutError

    result.wait = timeout
    with pytest.raises(TelegramOperationError, match="timed out"):
        TdlibAdapter._await(adapter, result, "read")


@pytest.mark.parametrize("name", [
    "get_me", "list_chats", "get_chat", "get_messages", "search_messages", "find_voice_messages",
    "recent_private_incoming", "send_message", "reply_message", "download_attachment", "send_document",
])
def test_adapter_deadline(name):
    class Offline(FakeAdapter):
        def start(self):
            super().start()
            raise TelegramOperationError("Telegram operation timed out: synthetic")

    adapter = Offline(account="personal")

    async def run():
        async with Client(create_server(TelegramService(lambda _: adapter), files=True)) as client:
            async def call():
                return await client.call_tool("telegram_" + name, CASES[name])

            results = await asyncio.gather(call(), call())
            assert all(r.is_error and "timed out" in r.content[0].text for r in results)
            assert adapter.closed == adapter.started == 2
            assert not adapter.sent and not adapter.replied

    asyncio.run(run())


@pytest.mark.parametrize("name", [
    "get_me", "list_chats", "get_chat", "get_messages", "search_messages",
    "recent_private_incoming", "send_message", "reply_message", "upload_file",
])
def test_parallel_success(name, monkeypatch):
    monkeypatch.setattr(file_service, "_download", lambda *a, **kw: b"synthetic")
    adapter = FakeAdapter(account="personal")
    args = CASES[name].copy()
    if name == "reply_message":
        args["reply_to_message_id"] = "10"

    async def run():
        async with Client(create_server(TelegramService(lambda _: adapter), files=True)) as client:
            async def call():
                return await client.call_tool("telegram_" + name, args)

            results = await asyncio.gather(call(), call())
            assert all(not r.is_error and r.structured_content for r in results)
            assert adapter.closed == adapter.started
            if name in ("send_message", "reply_message"):
                assert len(adapter.sent) + len(adapter.replied) == 1
                assert sum(r.structured_content["replayed"] for r in results) == 1
            if name == "upload_file":
                assert len({r.structured_content["file_handle"] for r in results}) == 2

    asyncio.run(run())

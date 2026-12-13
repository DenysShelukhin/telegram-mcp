"""Exercise the deployed HTTP response mode with a synthetic Telegram boundary."""
import asyncio
import base64
import json
import socket
import threading
import time

import pytest
import uvicorn
from mcp import Client

from telegram_core.files import MAX_BYTES, verify_file
from telegram_mcp.http_server import HTTP_TRANSPORT_SECURITY
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService
from test_files import ServiceAdapter


@pytest.mark.parametrize("mode,version", [("legacy", "2025-11-25"), ("auto", "2026-07-28")])
def test_direct_files(mode, version):
    data = b"x" * MAX_BYTES
    info = verify_file(data, "Файл #1.bin")
    adapter = ServiceAdapter()
    adapter.download_attachment = lambda *args, **kwargs: (info, data)
    app = create_server(TelegramService(lambda _: adapter), files=True).streamable_http_app(
        json_response=True, transport_security=HTTP_TRANSPORT_SECURITY,
    )

    async def verify(url):
        async with Client(url, mode=mode) as client:
            assert client.protocol_version == version
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert len(tools) == 17
            for name in ["telegram_upload_file", "telegram_download_attachment", "telegram_send_document"]:
                assert "ui" not in (tools[name].meta or {})
                assert not tools[name].annotations.read_only_hint
            assert tools["telegram_file_card"].meta["ui"]["resourceUri"].startswith("ui://")
            args = dict(account="test", chat_id="42", message_id="1", attachment_id="sample")
            result = await client.call_tool("telegram_download_attachment", args)
            assert not result.is_error
            text, binary = result.content
            assert json.loads(text.text) == result.structured_content
            assert binary.type == "resource" and binary.resource.mime_type == info.mime_type
            assert base64.b64decode(binary.resource.blob, validate=True) == data
            handle = result.structured_content["file_handle"]
            assert handle not in str(binary.resource.uri)
            meta = await client.call_tool("telegram_download_attachment", dict(args, delivery="metadata"))
            assert len(meta.content) == 1 and meta.structured_content["file_handle"] == handle
            card = await client.call_tool("telegram_file_card", {"account": "test", "file_handle": handle})
            assert card.structured_content["sha256"] == info.sha256
            denied = await client.call_tool("telegram_file_card", {"account": "personal", "file_handle": handle})
            assert denied.is_error
            error = await client.call_tool("telegram_send_message", {"text": "private-marker"})
            assert error.is_error and "private-marker" not in error.content[0].text

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            asyncio.run(verify(f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"))
        finally:
            server.should_exit = True
            thread.join(5)

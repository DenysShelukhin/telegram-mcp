"""Local SDK only. No external calls. Substitute the native HTTPS response."""
import asyncio
import json
from pathlib import Path

from mcp import Client
import pytest

from telegram_mcp import file_service
from telegram_mcp.server import create_server

manifest = json.loads(Path(__file__).parent.joinpath("fixtures/manifest.json").read_text())


@pytest.mark.parametrize("name", sorted(manifest))
def test_export(name, monkeypatch):
    data = (Path(__file__).parent.joinpath("fixtures") / name).read_bytes()
    monkeypatch.setattr(file_service, "_download", lambda *a, **kw: data)
    native = {"file_name": name, "file_id": "synthetic", "download_url": "https://example.invalid/file",
              "mime_type": manifest[name]["mime_type"]}

    async def run():
        async with Client(create_server(files=True)) as client:
            upload = await client.call_tool("telegram_upload_file", {"file": native})
            assert upload.structured_content["sha256"] == manifest[name]["sha256"]
            args = {"file_handle": upload.structured_content["file_handle"]}
            pending = await client.call_tool("telegram_get_exported_file", args)
            assert pending.is_error and "native_export_pending" in pending.content[0].text
            result = await client.call_tool("telegram_publish_file", dict(args, file=native))
            assert result.structured_content["status"] == "native_export_verified"
            for tool in ["telegram_file_bytes", "telegram_get_exported_file", "telegram_publish_file"]:
                other = dict(args, account="test")
                if tool == "telegram_publish_file":
                    other["file"] = native
                denied = await client.call_tool(tool, other)
                assert denied.is_error and "missing_or_expired" in denied.content[0].text
            exported = await client.call_tool("telegram_get_exported_file", args)
            assert exported.structured_content["file_uri"] == native

    asyncio.run(run())


@pytest.mark.parametrize("tool,args", [
    ("send_message", {"text": "SYNTHETIC_MARKER", "chat_id": "42"}),
    ("send_document", {"file": {"file_id": "test", "download_url": "https://example.invalid/?token=SYNTHETIC_MARKER"}}),
])
def test_error_redaction(tool, args):
    async def run():
        async with Client(create_server(files=True)) as client:
            result = await client.call_tool("telegram_" + tool, args)
            assert result.is_error
            assert "SYNTHETIC_MARKER" not in result.content[0].text

    asyncio.run(run())

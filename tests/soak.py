"""Bounded binary HTTP exercise. Run only in the offline Linux test container."""
import asyncio
import base64
import hashlib
import subprocess
import sys
from pathlib import Path

from mcp import Client

from telegram_core.files import verify_file
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService
from test_files import ServiceAdapter


def serve():
    adapter = ServiceAdapter()

    def attachment(chat_id, message_id, attachment_id, **kwargs):
        size = int(message_id)
        assert size in (1, 5, 10)
        data = b"x" * (size * 1024 * 1024)
        return verify_file(data, f"sample-{size}.bin"), data

    adapter.download_attachment = attachment
    server = create_server(TelegramService(lambda _: adapter), files=True)
    server.run(transport="streamable-http", host="127.0.0.1", port=8000, json_response=True)


def metrics(pid):
    root = Path("/proc") / str(pid)
    fields = {line.split(":")[0]: int(line.split()[1]) for line in (root / "status").read_text().splitlines()
              if line.startswith(("VmRSS:", "VmHWM:"))}
    return dict(**fields, fds=len(list((root / "fd").iterdir())))


async def exercise(pid):
    for _ in range(100):
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", 8000)
            writer.close()
            await writer.wait_closed()
            break
        except OSError:
            await asyncio.sleep(0.1)
    async with Client("http://127.0.0.1:8000/mcp", mode="legacy") as client:
        print("start KiB", metrics(pid), flush=True)
        handles = {}
        for step in range(90):
            size = (1, 5, 10)[step % 3]
            result = await client.call_tool("telegram_download_attachment", {
                "chat_id": "42", "message_id": str(size), "attachment_id": "sample", "account": "test",
            })
            assert not result.is_error
            handle = result.structured_content["file_handle"]
            assert handles.setdefault(size, handle) == handle
            data = base64.b64decode(result.content[1].resource.blob, validate=True)
            assert hashlib.sha256(data).digest() == hashlib.sha256(b"x" * (size * 1024 * 1024)).digest()
            if step < 3 or (step + 1) % 15 == 0:
                print(step + 1, size, metrics(pid), flush=True)
            await asyncio.sleep(1)
        assert len(set(handles.values())) == 3


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve()
    else:
        process = subprocess.Popen([sys.executable, __file__, "--serve"])
        try:
            asyncio.run(exercise(process.pid))
        finally:
            process.terminate()
            process.wait(timeout=10)

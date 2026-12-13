"""Standalone HTTP lab. Synthetic data only. No registration in Telegram MCP."""
import asyncio
import base64
import hashlib
import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from mcp import Client
from mcp.server import MCPServer
from mcp.types import BlobResourceContents, CallToolResult, EmbeddedResource, TextContent

manifest = json.loads(Path(__file__).parent.joinpath("fixtures/manifest.json").read_text())
lab = MCPServer("offline-blob-lab")


@lab.tool(structured_output=False)
def sample(name: str) -> CallToolResult:
    meta = manifest[name]
    data = (Path(__file__).parent.joinpath("fixtures") / name).read_bytes()
    resource = BlobResourceContents(uri="audit://synthetic/" + name, mime_type=meta["mime_type"],
                                    blob=base64.b64encode(data).decode("ascii"))
    return CallToolResult(content=[TextContent(type="text", text=name),
                                   EmbeddedResource(type="resource", resource=resource)],
                          structured_content=dict(meta, file_name=name))


async def check(url):
    for mode in ("legacy", "auto"):
        async with Client(url, mode=mode) as client:
            assert len((await client.list_tools()).tools) == 1
            for name, meta in manifest.items():
                result = await client.call_tool("sample", {"name": name})
                assert not result.is_error and result.structured_content["file_name"] == name
                resource = result.content[1].resource
                data = base64.b64decode(resource.blob, validate=True)
                assert hashlib.sha256(data).hexdigest() == meta["sha256"]
                assert resource.mime_type == meta["mime_type"]
                print(mode, client.protocol_version, name, "PASS")


if __name__ == "__main__":
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        app = lab.streamable_http_app(host="127.0.0.1")
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            asyncio.run(check(f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"))
        finally:
            server.should_exit = True
            thread.join(5)

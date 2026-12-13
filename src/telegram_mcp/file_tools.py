"""Direct file delivery with an opt-in export card for older hosts."""
from __future__ import annotations

import base64
import logging
import json
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from mcp.server import MCPServer
from mcp.server.extension import Extension
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import BlobResourceContents, CallToolResult, EmbeddedResource, ImageContent, TextContent, ToolAnnotations
from telegram_core.config import DEFAULT_ACCOUNT_ALIAS
from telegram_core.errors import TelegramCoreError
from telegram_core.files import FileError

from .file_probe import FileInput
from .file_service import FileService
from .policy import Capability
from .service import TelegramService

logger = logging.getLogger(__name__)

UI_URI = "ui://telegram/files-v6.html"
FILE_TOOLS = {"telegram_upload_file", "telegram_download_attachment", "telegram_send_document",
              "telegram_get_exported_file", "telegram_file_card", "telegram_file_bytes", "telegram_publish_file"}
UI_META = {"ui": {"resourceUri": UI_URI}, "openai/outputTemplate": UI_URI}
APP_META = {"ui": {"visibility": ["app"]}, "openai/visibility": "private", "openai/widgetAccessible": True}
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
STAGE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
FETCH = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
SEND = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True, idempotent_hint=True)


class FileUIExtension(Extension):
    identifier = "io.modelcontextprotocol/ui"

    def settings(self) -> dict[str, Any]:
        return {"mimeTypes": ["text/html;profile=mcp-app"]}


def safe(call: Any) -> Any:
    try:
        return call()
    except (FileError, TelegramCoreError) as error:
        # Operational failures are tool results, not invalid JSON-RPC arguments.
        code = str(error)
        if code in {"local_file_storage_byte_capacity", "local_attachment_transfer_busy", "file_storage_failed"}:
            return CallToolResult(is_error=True, content=[TextContent(type="text", text=json.dumps({
                "error": code, "source": "telegram_mcp", "retryable": True,
                "retry_after_seconds": 5 if code.endswith("busy") else 30,
            }))])
        raise ToolError(code) from None
    except Exception:
        # Never let SDK logs expose native references, paths or payloads.
        raise ToolError("file_operation_failed") from None


def register_file_tools(server: MCPServer, telegram: TelegramService, files: FileService | None = None) -> FileService:
    files = files or FileService(telegram)

    @server.tool(meta={"openai/fileParams": ["file"]}, annotations=FETCH)
    def telegram_upload_file(file: FileInput, file_name: str | None = None, expected_sha256: str | None = None,
                             account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, Any]:
        """Receive one ChatGPT attachment or generated/Drive-downloaded native file, up to 10 MiB. Accepts any document format; 10 MiB is the current server memory budget. Returns an account-bound handle for 10 minutes and SHA-256. Never supply a server path or Drive URL. Reading, analysis and document creation are ChatGPT's responsibility."""
        return safe(lambda: files.upload(file, file_name=file_name, expected_sha256=expected_sha256, account=account))

    @server.tool(annotations=STAGE)
    def telegram_download_attachment(
        chat_id: str, message_id: str, attachment_id: str, account: str = DEFAULT_ACCOUNT_ALIAS,
        delivery: Literal["auto", "file", "metadata"] = "auto",
    ) -> CallToolResult:
        """Fetch one selected attachment. Auto returns JPEG/PNG/WebP/GIF as an image for analysis and
        other files as an embedded binary resource. Use file for original image bytes or transfer.
        Use the host-provided attachment with file tools or another connector. Never substitute the
        resource URI, handle or base64 for a native file. Check actual access. For a host result-size
        error retry with metadata to obtain a temporary handle. Process a series sequentially."""
        def download() -> CallToolResult:
            result = files.download(chat_id, message_id, attachment_id, account=account)
            if delivery == "metadata":
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(result))],
                                      structured_content=result)
            with files.store.lease(account, result["file_handle"]) as (entry, data):
                info = entry.info
                encoded = base64.b64encode(data).decode("ascii")
            if delivery == "auto" and info.mime_type in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
                block = ImageContent(type="image", mime_type=info.mime_type, data=encoded)
                result["image_content_included"] = True
            else:
                resource = BlobResourceContents(
                    uri=f"telegram-attachment://file/{info.sha256}/{quote(info.file_name, safe='')}",
                    mime_type=info.mime_type,
                    blob=encoded,
                )
                block = EmbeddedResource(type="resource", resource=resource)
                result["binary_resource_included"] = True
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(result)), block],
                                  structured_content=result)
        return safe(download)

    @server.tool(meta=UI_META, annotations=READ)
    def telegram_file_card(file_handle: str, account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, Any]:
        """Optional legacy export UI. Only open on explicit request for the manual file card.
        Ordinary attachment downloads and document sends work directly without this tool."""
        def metadata() -> dict[str, Any]:
            telegram._policy.require(account, Capability.READ)
            with files.store.lease(account, file_handle) as (entry, _):
                return entry.to_dict()
        return safe(metadata)

    @server.tool(meta={"openai/fileParams": ["file"]}, annotations=SEND)
    def telegram_send_document(file: FileInput, idempotency_key: str, caption: str = "",
                               chat_id: str | None = None, chat_query: str | None = None,
                               file_name: str | None = None, expected_sha256: str | None = None,
                               account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, Any]:
        """Send a selected ChatGPT file directly to one recipient as a Telegram document. Prefer chat_query for a name or @username; ambiguous recipients return candidates without sending. Any format within the current 10 MiB server memory budget, optional caption. No preliminary upload tool or handle needed. Returns a confirmed final message_id. Use a separate idempotency key per file; on uncertain results reuse the SAME key to reconcile, never blindly resend with a new key."""
        return safe(lambda: files.send_file(file, idempotency_key, caption=caption, chat_id=chat_id,
                    chat_query=chat_query, file_name=file_name, expected_sha256=expected_sha256, account=account))

    @server.tool(annotations=READ)
    def telegram_get_exported_file(file_handle: str, account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, Any]:
        """Get the native ChatGPT file reference AFTER card export and byte-for-byte verification. Use ChatGPT's file tools to read/analyze or download it, or the connected Drive upload tool to save it. Native-export verification does not alone prove the client can read/download the file; test actual access."""
        return safe(lambda: files.exported(account, file_handle))

    @server.tool(meta=APP_META, annotations=READ, structured_output=False)
    def telegram_file_bytes(file_handle: str, offset: int = 0, account: str = DEFAULT_ACCOUNT_ALIAS) -> CallToolResult:
        """App-only: bounded 256 KiB file chunk for native export. No contents in model-visible output."""
        def chunk() -> CallToolResult:
            telegram._policy.require(account, Capability.READ)
            if offset < 0 or offset % (256 * 1024):
                raise FileError("file_chunk_offset_invalid")
            logger.info("native_export_chunk_requested account=%s offset=%d", account, offset)
            with files.store.lease(account, file_handle) as (entry, data):
                if offset >= len(data):
                    raise FileError("file_chunk_offset_invalid")
                value = {**entry.to_dict(), "offset": offset,
                         "base64": base64.b64encode(data[offset:offset + 256 * 1024]).decode("ascii")}
                logger.info("native_export_chunk_ready account=%s offset=%d size_bytes=%d", account, offset,
                            len(data[offset:offset + 256 * 1024]))
                return CallToolResult(content=[TextContent(type="text", text="File chunk ready for the export card.")],
                                      meta={"fileChunk": value})
        return safe(chunk)

    @server.tool(meta={**APP_META, "openai/fileParams": ["file"]}, annotations=FETCH)
    def telegram_publish_file(file_handle: str, file: FileInput, account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, Any]:
        """App-only: verify the native ChatGPT export matches the staged original bytes and hash."""
        return safe(lambda: files.publish(account, file_handle, file))

    def file_card() -> str:
        return Path(__file__).with_name("file_card.html").read_text(encoding="utf-8")

    # Existing ChatGPT connections can retain the preceding descriptor's URI.
    # Both addresses serve the same current card, with the same restricted CSP.
    for uri in (UI_URI, "ui://telegram/files-v5.html", "ui://telegram/files-v4.html", "ui://telegram/files-v3.html", "ui://telegram/files-v2.html", "ui://telegram/files.html"):
        server.resource(uri, mime_type="text/html;profile=mcp-app",
                        meta={"ui": {"csp": {"connectDomains": [], "resourceDomains": []}},
                              "openai/ui": {"availableDisplayModes": ["inline"]}})(file_card)

    return files

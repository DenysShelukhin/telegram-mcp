"""Opt-in synthetic file transport probe. No Telegram or filesystem inputs."""

from __future__ import annotations

import asyncio
import hashlib
import http.client
import ipaddress
import json
import logging
import queue
import re
import secrets
import socket
import ssl
import threading
import time
from typing import Annotated, Any
from urllib.parse import urlsplit

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import CallToolResult, ResourceLink, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field, ValidationError

PROBE_SHA256 = "ab907845ede0b66b1b73d04882a3f7cbf990ff34520c7c3dd693b006d2265f6d"
PROBE_SIZE = 664
PROBE_NAME = "transport-probe.pdf"
DOWNLOAD_HOST = "files.oaiusercontent.com"
# Exact additional origin observed from the authenticated native file bridge.
# No suffix matching or wildcard domains. Activating this revision requires
# approval because it extends the diagnostic's network destination allowlist.
NATIVE_DOWNLOAD_HOST = "sdmntprnortheu.oaiusercontent.com"
DOWNLOAD_HOSTS = frozenset({DOWNLOAD_HOST, NATIVE_DOWNLOAD_HOST})
TTL_SECONDS = 600
MAX_RECEIPTS = 4
DOWNLOAD_TIMEOUT = 10
RESOURCE_PREFIX = "telegram-file-probe://received/"
PROBE_TOOLS = {"telegram_file_probe_receive", "telegram_file_probe_result"}
MAX_FILE_ID_LENGTH = 512
_DNS_SLOTS = threading.BoundedSemaphore(4)


class _ProbeResourceLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # The SDK logs even anticipated resource errors at INFO with the full
        # URI. Suppress those diagnostic records, including any traceback.
        if RESOURCE_PREFIX in record.getMessage():
            return False
        if record.exc_info and RESOURCE_PREFIX in logging.Formatter().formatException(record.exc_info):
            return False
        return True


class ChatGPTFile(BaseModel):
    # Input values must never occur in error messages or SDK exception logs.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    download_url: str
    file_id: str
    mime_type: str = ""
    file_name: str = ""


# Keep the documented object schema, but validate inside the handler. The SDK's
# generated outer argument model otherwise echoes a bare path in model errors,
# despite the nested ChatGPTFile.hide_input_in_errors setting.
FileInput = Annotated[Any, Field(json_schema_extra=ChatGPTFile.model_json_schema())]


class ProbeError(ValueError):
    """Only fixed, public diagnostic codes are exposed to clients."""


def _url_shape(value: Any) -> dict[str, Any]:
    """Describe a transport value without retaining paths or URL credentials."""
    types = {str: "string", dict: "object", list: "array", bool: "boolean", int: "number", float: "number"}
    shape: dict[str, Any] = {"type": types.get(type(value), "null" if value is None else "other")}
    if not isinstance(value, str):
        return shape
    try:
        # Reject oversized/control-bearing text before parsing, even for diagnostics.
        if len(value) > 8192 or any(ord(c) <= 32 or ord(c) == 127 for c in value):
            return shape
        parsed = urlsplit(value)
        if not re.fullmatch(r"[a-z][a-z0-9+.-]{0,15}", parsed.scheme):
            return shape  # Plain local paths are never read or echoed.
        hostname = parsed.hostname
        # Never echo malformed authority text as a hostname. Userinfo, ports,
        # paths, query strings and fragments never enter the returned shape.
        safe_hostname = None
        if hostname:
            try:
                safe_hostname = str(ipaddress.ip_address(hostname))
            except ValueError:
                if len(hostname) <= 253 and all(
                    re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in hostname.split(".")
                ):
                    safe_hostname = hostname
        shape.update(scheme=parsed.scheme, hostname=safe_hostname)
    except ValueError:
        pass
    return shape


def _validate_url(url: str, *, allowed_hosts: frozenset[str] | None = DOWNLOAD_HOSTS) -> tuple[str, str]:
    try:
        if len(url) > 8192 or any(ord(c) <= 32 or ord(c) == 127 for c in url):
            raise ValueError
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443)
            or (allowed_hosts is not None and parsed.netloc not in {
                authority for host in allowed_hosts for authority in (host, host + ":443")})
            or parsed.fragment
            or not parsed.path.startswith("/")
        ):
            raise ValueError
    except ValueError:
        diagnostic = {"file_type": "object", "download_url": _url_shape(url)}
        raise ProbeError(
            "probe_url_rejected: invalid HTTPS file URL; "
            "transport_shape=" + json.dumps(diagnostic, separators=(",", ":"))
        ) from None
    return parsed.hostname, parsed.path + ("?" + parsed.query if parsed.query else "")


def _public_address(host: str) -> str:
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses:
        raise ProbeError("probe_dns_failed")
    # Validate every answer, then pin a single address for the actual connection.
    for result in addresses:
        address = ipaddress.ip_address(result[4][0])
        if not address.is_global or address.is_multicast:
            raise ProbeError("probe_private_address_rejected")
    return addresses[0][4][0]


def _download(file: ChatGPTFile, *, max_bytes: int = PROBE_SIZE,
              expected_size: int | None = PROBE_SIZE, timeout: int = DOWNLOAD_TIMEOUT,
              allowed_hosts: frozenset[str] | None = DOWNLOAD_HOSTS) -> bytes:
    host, target = _validate_url(file.download_url, allowed_hosts=allowed_hosts)
    connection: http.client.HTTPSConnection | None = None
    try:
        deadline = time.monotonic() + timeout
        address = _resolve_public_address(host, deadline - time.monotonic())
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProbeError("probe_download_timeout")
        connection = http.client.HTTPSConnection(host, timeout=remaining, context=ssl.create_default_context())
        # HTTPSConnection still uses the original hostname for TLS/SNI and
        # certificate verification, but connects only to the validated IP.
        connection._create_connection = lambda endpoint, timeout, source_address=None: socket.create_connection(
            (address, 443), timeout, source_address
        )
        connection.request("GET", target, headers={"Accept": "*/*", "Accept-Encoding": "identity"})
        transport_socket = connection.sock
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProbeError("probe_download_timeout")
        if transport_socket is not None:
            transport_socket.settimeout(remaining)
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ProbeError("probe_redirect_rejected")
        if response.status != 200:
            raise ProbeError("probe_download_http_error")
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ProbeError("probe_content_encoding_rejected")
        declared_size = response.getheader("Content-Length")
        if declared_size is not None:
            if not declared_size.isascii() or not declared_size.isdecimal():
                raise ProbeError("probe_size_mismatch")
            size = int(declared_size)
            if size > max_bytes or (expected_size is not None and size != expected_size):
                raise ProbeError("probe_size_mismatch")
        data = bytearray()
        # read1 prevents slow, continuous responses from resetting an unbounded
        # read timeout. Read at most one byte beyond the exact fixture size.
        while len(data) <= max_bytes:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProbeError("probe_download_timeout")
            if transport_socket is not None:
                transport_socket.settimeout(remaining)
            chunk = response.read1(min(65536, max_bytes + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if declared_size is not None and len(data) != int(declared_size):
            raise ProbeError("probe_size_mismatch")
        return bytes(data)
    except ProbeError:
        raise
    except (TimeoutError, socket.timeout):
        raise ProbeError("probe_download_timeout") from None
    except Exception:
        # Library/network exceptions can contain a signed URL: never expose or log them.
        raise ProbeError("probe_download_failed") from None
    finally:
        if connection is not None:
            connection.close()


def _resolve_public_address(host: str, timeout: float) -> str:
    # System getaddrinfo has no per-call timeout. A bounded daemon resolver
    # pool prevents slow DNS from defeating the transfer deadline or creating
    # unlimited abandoned workers. Only a validated hostname enters it.
    if not _DNS_SLOTS.acquire(blocking=False):
        raise ProbeError("probe_dns_busy")
    result: queue.Queue[Any] = queue.Queue(maxsize=1)
    def resolve() -> None:
        try:
            result.put(_public_address(host))
        except Exception as error:
            result.put(error)
        finally:
            _DNS_SLOTS.release()
    threading.Thread(target=resolve, daemon=True).start()
    try:
        value = result.get(timeout=max(0, timeout))
    except queue.Empty:
        raise ProbeError("probe_download_timeout") from None
    if isinstance(value, Exception):
        raise value
    return value


class FileProbe:
    def __init__(self) -> None:
        self._receipts: dict[str, tuple[float, bytes]] = {}
        self._lock = threading.Lock()

    def _cleanup(self) -> None:
        now = time.monotonic()
        self._receipts = {key: value for key, value in self._receipts.items() if value[0] > now}

    def receive(self, file: ChatGPTFile) -> dict[str, Any]:
        # file_id is an opaque reference, not a filename, path or authorization
        # credential. OpenAI declares a string, not a file-/file_ prefix format.
        # Never dereference it; retain only basic bounded-metadata validation.
        if (not file.file_id.strip() or len(file.file_id) > MAX_FILE_ID_LENGTH
                or any(ord(c) < 32 or ord(c) == 127 for c in file.file_id)):
            diagnostic = {"file_type": "object", "file_id": {"type": "string"},
                          "download_url": _url_shape(file.download_url)}
            raise ProbeError("probe_file_reference_rejected; transport_shape="
                             + json.dumps(diagnostic, separators=(",", ":")))
        if file.file_name not in {"", PROBE_NAME} or file.mime_type not in {"", "application/pdf"}:
            raise ProbeError("probe_fixture_required: attach transport-probe.pdf only")
        data = _download(file)
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != PROBE_SIZE:
            raise ProbeError("probe_size_mismatch: only the 664-byte synthetic PDF is allowed")
        if digest != PROBE_SHA256:
            raise ProbeError("probe_sha256_mismatch: only the exact synthetic PDF is allowed")
        receipt = secrets.token_hex(16)
        with self._lock:
            self._cleanup()
            # A bounded diagnostic ring; URLs and incoming file IDs are not retained.
            if len(self._receipts) >= MAX_RECEIPTS:
                self._receipts.pop(next(iter(self._receipts)))
            self._receipts[receipt] = (time.monotonic() + TTL_SECONDS, data)
        return {
            "status": "received_and_verified",
            "receipt": receipt,
            "file_name": PROBE_NAME,
            "mime_type": "application/pdf",
            "size_bytes": len(data),
            "sha256": digest,
            "expires_in_seconds": TTL_SECONDS,
        }

    def read(self, receipt: str) -> bytes:
        if not re.fullmatch(r"[a-f0-9]{32}", receipt):
            raise ProbeError("probe_receipt_invalid")
        with self._lock:
            self._cleanup()
            entry = self._receipts.get(receipt)
            if entry is None:
                raise ProbeError("probe_receipt_missing_or_expired: upload the synthetic PDF again")
            return entry[1]


def register_file_probe(server: MCPServer) -> None:
    logger = logging.getLogger("mcp.server.mcpserver.server")
    if not any(isinstance(f, _ProbeResourceLogFilter) for f in logger.filters):
        logger.addFilter(_ProbeResourceLogFilter())
    probe = FileProbe()
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

    @server.tool(meta={"openai/fileParams": ["file"]}, annotations=read_only)
    async def telegram_file_probe_receive(file: FileInput) -> dict[str, Any]:
        """Diagnostic only: receive the attached transport-probe.pdf through ChatGPT fileParams, verify its exact bytes and SHA-256, and retain it in bounded memory for 10 minutes. No Telegram calls. Never supply a server path or an invented file URL."""
        try:
            validated = ChatGPTFile.model_validate(file)
        except ValidationError:
            diagnostic = {"file_type": "object", "download_url": _url_shape(file.get("download_url"))} if isinstance(file, dict) else {"file": _url_shape(file)}
            raise ToolError("probe_file_object_required; transport_shape=" + json.dumps(diagnostic, separators=(",", ":"))) from None
        try:
            return await asyncio.to_thread(probe.receive, validated)
        except ProbeError as exc:
            raise ToolError(str(exc)) from None

    @server.tool(annotations=read_only, structured_output=False)
    def telegram_file_probe_result(receipt: str) -> CallToolResult:
        """Return the same received synthetic PDF as an MCP resource_link. Use the receipt from telegram_file_probe_receive. The client must read the resource and offer an actual downloadable file; a URI or metadata alone does not prove transport. No Telegram calls."""
        try:
            data = probe.read(receipt)
        except ProbeError as exc:
            raise ToolError(str(exc)) from None
        metadata = {"size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        return CallToolResult(content=[
            TextContent(type="text", text=f"Verified synthetic PDF: {metadata['size_bytes']} bytes; SHA-256 {metadata['sha256']}."),
            ResourceLink(uri=RESOURCE_PREFIX + receipt + "/" + PROBE_NAME, name=PROBE_NAME,
                         mime_type="application/pdf", size=len(data)),
        ])

    @server.resource(RESOURCE_PREFIX + "{receipt}/" + PROBE_NAME, mime_type="application/pdf")
    def received_pdf(receipt: str) -> bytes:
        try:
            return probe.read(receipt)
        except ProbeError as exc:
            raise ResourceError(str(exc)) from None

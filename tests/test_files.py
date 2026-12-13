from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from pathlib import Path

import pytest
from mcp import Client

from telegram_core.config import AccountConfig
from telegram_core.errors import AmbiguousWriteError, IdempotencyConflictError
from telegram_core.files import FileError, MAX_BYTES, read_trusted_file, verify_file
from telegram_core.models import Chat, ChatKind, Message
from telegram_core.tdlib_adapter import TdlibAdapter
from telegram_mcp import file_service
from telegram_mcp import file_probe as transport
from telegram_mcp.file_service import FileService
from telegram_mcp.file_store import FileStore
from telegram_mcp.file_tools import FILE_TOOLS, UI_URI, register_file_tools
from telegram_mcp.policy import PolicyDeniedError
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService

from fixture_factory import synthetic_pdf

PDF = synthetic_pdf()
SHA = hashlib.sha256(PDF).hexdigest()
NATIVE = {"file_id": "opaque-id", "download_url": "https://files.oaiusercontent.com/sensitive?token=secret",
          "file_name": "transport-probe.pdf", "mime_type": "application/pdf"}


@pytest.mark.parametrize("name,mime,data", [
    ("synthetic.pdf", "application/pdf", PDF),
    ("archive.zip", "application/zip", b"opaque archive"),
    ("program.exe", "application/octet-stream", b"MZ synthetic"),
    ("unknown.xyz123", "application/octet-stream", b"\x00\xff"),
    ("legacy.txt", "text/plain", b"\xff\xfelegacy"),
    ("README", "application/octet-stream", b"synthetic"),
    ("synthetic.docx", "custom/type", b"opaque"),
])
def test_arbitrary_formats_preserve_bytes(name, mime, data):
    info = verify_file(data, name, mime)
    assert info.sha256 == hashlib.sha256(data).hexdigest()
    assert info.file_name == name and info.size_bytes == len(data)


@pytest.mark.parametrize("name", ["../test.pdf", "/tmp/test.pdf", "a\\test.pdf", "a\n.pdf", ""])
def test_names(name):
    with pytest.raises(FileError):
        verify_file(PDF, name)


def test_size_and_hash_and_mime():
    assert verify_file(b"a" * MAX_BYTES, "limit.txt").size_bytes == MAX_BYTES
    for data in (b"", b"a" * (MAX_BYTES + 1)):
        with pytest.raises(FileError, match="size"):
            verify_file(data, "limit.txt")
    with pytest.raises(FileError, match="sha256"):
        verify_file(PDF, "synthetic.pdf", expected_sha256="0" * 64)
    with pytest.raises(FileError, match="mime"):
        verify_file(PDF, "synthetic.pdf", "image/png\nheader")
    assert verify_file(PDF, "synthetic.pdf", "custom/type").mime_type == "custom/type"


def test_trusted_reader_rejects_paths_and_symlinks(tmp_path):
    root = tmp_path / "trusted"
    root.mkdir()
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(PDF)
    (root / "link.pdf").symlink_to(outside)
    (root / "dir").symlink_to(tmp_path, target_is_directory=True)
    for path in (outside, root / "link.pdf", root / "dir" / "outside.pdf", root / ".." / "outside.pdf"):
        with pytest.raises(FileError, match="path"):
            read_trusted_file(root, path)
    own = root / "own.pdf"
    own.write_bytes(PDF)
    assert read_trusted_file(root, own) == PDF


@pytest.fixture
def store():
    result = FileStore(janitor=False)
    yield result
    result.close()


def test_store_isolation_quota_integrity(store):
    item = store.put("test", PDF, "synthetic.pdf")
    assert item.path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileError, match="handle"):
        with store.lease("personal", item.handle):
            pass
    for index in range(40):
        store.put("test", PDF + str(index).encode(), "synthetic.pdf")
    store.put("personal", PDF, "synthetic.pdf")
    item.path.write_bytes(PDF + b"changed")
    with pytest.raises(FileError, match="sha256"):
        with store.lease("test", item.handle):
            pass


def test_store_byte_quota(store):
    for index in range(3):
        store.put("test", bytes([index]) * MAX_BYTES, "synthetic.txt")
    with pytest.raises(FileError, match="capacity"):
        store.put("test", b"a" * MAX_BYTES, "synthetic.txt")


def test_active_cleanup_removes_bytes_and_native_references():
    store = FileStore(ttl=1)
    try:
        item = store.put("test", PDF, "synthetic.pdf")
        store.native_refs[item.handle] = NATIVE
        deadline = time.monotonic() + 3
        while item.path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not item.path.exists() and not store.native_refs
        with pytest.raises(FileError, match="expired"):
            with store.lease("test", item.handle):
                pass
    finally:
        store.close()
    assert not store.root.exists()


class Result:
    error = False
    error_info = None
    def __init__(self, update):
        self.update = update
    def wait(self, **kwargs):
        pass


def raw_document(mid=100, chat=42, *, pending=False, file_id=7, caption=""):
    raw = {"id": mid, "chat_id": chat, "date": 1000, "is_outgoing": True,
           "content": {"@type": "messageDocument", "caption": {"text": caption},
                       "document": {"file_name": "transport-probe.pdf", "mime_type": "application/pdf",
                                    "document": {"id": file_id, "size": len(PDF)}}}}
    if pending:
        raw["sending_state"] = {"@type": "messageSendingStatePending"}
    return raw


class DocumentClient:
    def __init__(self, root, *, uncertain=False):
        self.root = root
        self.calls = []
        self.handlers = {}
        self.raw = raw_document()
        self.uncertain = uncertain
        self.next_id = 100
        self.download_path = root / "synthetic.pdf"

    def add_update_handler(self, kind, handler):
        self.handlers[kind] = handler
    def remove_update_handler(self, kind, handler):
        self.handlers.pop(kind, None)
    def call_method(self, method, params=None):
        self.calls.append((method, params))
        if method == "getMessage":
            return Result(self.raw)
        if method == "downloadFile":
            self.root.mkdir(parents=True, exist_ok=True)
            self.download_path.write_bytes(PDF)
            return Result({"id": 7, "local": {"path": str(self.download_path), "is_downloading_completed": True}})
        if method in {"cancelDownloadFile", "deleteFile"}:
            return Result({"@type": "ok"})
        assert method == "sendMessage"
        content = params["input_message_content"]
        assert content["@type"] == "inputMessageDocument"
        document=content["document"]
        assert document["@type"] == "inputDocument" and document["disable_content_type_detection"]
        assert Path(document["document"]["path"]).read_bytes() == PDF
        self.raw = raw_document(self.next_id, params["chat_id"], pending=self.uncertain,
                                caption=content["caption"]["text"])
        self.next_id += 1
        return Result(self.raw)


@pytest.fixture
def adapter(tmp_path):
    cfg = AccountConfig("test", 1234, "hash", "mock-phone-0-0", "key", tmp_path / "accounts" / "test", request_timeout=0.01)
    result = TdlibAdapter(cfg)
    result._client = DocumentClient(cfg.tdlib_dir)
    return result


def test_attachment_binding_metadata_and_download(adapter):
    raw = raw_document()
    normalized = adapter._normalize_message(raw)
    item = normalized.attachments[0]
    assert item.account == "test" and item.chat_id == "42" and item.message_id == "100"
    assert item.file_name == "transport-probe.pdf" and item.size_bytes == 664
    assert Message.from_dict(normalized.to_dict()) == normalized
    other = TdlibAdapter(AccountConfig("personal", 1234, "hash", "mock-phone-0-0", "key", adapter.config.state_dir / "personal"))
    assert other._normalize_message(raw).attachments[0].attachment_id != item.attachment_id
    info, data = adapter.download_attachment("42", "100", item.attachment_id)
    assert data == PDF and info.sha256 == SHA
    assert [m for m, _ in adapter._client.calls][-2:] == ["cancelDownloadFile", "deleteFile"]
    count = len(adapter._client.calls)
    with pytest.raises(FileError, match="not_found"):
        adapter.download_attachment("42", "100", "f" * 64)
    assert [m for m, _ in adapter._client.calls[count:]] == ["getMessage"]
    with pytest.raises(FileError, match="binding"):
        adapter.download_attachment("43", "100", item.attachment_id)


def test_photos_metadata_and_missing_video(adapter):
    raw = raw_document()
    raw["content"] = {"@type": "messagePhoto", "photo": {"sizes": [
        {"photo": {"id": 1, "size": 20}}, {"photo": {"id": 2, "size": 200}}]}}
    item = adapter._normalize_message(raw).attachments[0]
    assert item.file_name == "photo-100.jpg" and item.size_bytes == 200
    raw["content"] = {"@type": "messageVideo"}
    assert not adapter._normalize_message(raw).attachments


def test_download_limit_before_network(adapter):
    adapter._client.raw["content"]["document"]["document"]["size"] = MAX_BYTES + 1
    item = adapter._normalize_message(adapter._client.raw).attachments[0]
    with pytest.raises(FileError, match="size"):
        adapter.download_attachment("42", "100", item.attachment_id)
    assert all(m != "downloadFile" for m, _ in adapter._client.calls)


def test_document_final_id_and_replays(adapter, store):
    entry = store.put("test", PDF, "transport-probe.pdf")
    first = adapter.send_document("42", entry.path, entry.info, caption="synthetic", idempotency_key="one")
    assert first.message.message_id == "100" and not first.replayed
    replay = adapter.send_document("42", entry.path, entry.info, caption="synthetic", idempotency_key="one")
    assert replay.replayed and replay.message.message_id == "100"
    assert len(adapter._client.calls) == 1
    for changed in ({"caption": "different"}, {"chat_id": "43"}):
        with pytest.raises(IdempotencyConflictError):
            adapter.send_document(changed.get("chat_id", "42"), entry.path, entry.info,
                                  caption=changed.get("caption", "synthetic"), idempotency_key="one")
    changed = store.put("test", PDF + b"changed", "transport-probe.pdf")
    with pytest.raises(IdempotencyConflictError):
        adapter.send_document("42", changed.path, changed.info, caption="synthetic", idempotency_key="one")
    # A separate second key never changes the first successful operation.
    adapter._client.uncertain = True
    with pytest.raises(AmbiguousWriteError):
        adapter.send_document("42", entry.path, entry.info, idempotency_key="two")
    assert adapter.send_document("42", entry.path, entry.info, caption="synthetic", idempotency_key="one").replayed
    assert len([m for m, _ in adapter._client.calls if m == "sendMessage"]) == 2


def test_pending_send_waits_for_final_event(adapter, store):
    client = adapter._client
    original = client.call_method
    def call(method, params=None):
        if method == "sendMessage":
            client.uncertain = True
            result = original(method, params)
            final = raw_document(777, caption=params["input_message_content"]["caption"]["text"])
            client.handlers["updateMessageSendSucceeded"]({"@type": "updateMessageSendSucceeded",
                                                          "old_message_id": result.update["id"], "message": final})
            return result
        return original(method, params)
    client.call_method = call
    entry = store.put("test", PDF, "transport-probe.pdf")
    result = adapter.send_document("42", entry.path, entry.info, idempotency_key="final")
    assert result.message.message_id == "777"
    assert adapter._idempotency.document_evidence("test", "final") == "777"
    assert not client.handlers


def test_ambiguous_send_reconciles_content_without_resend(adapter, store):
    entry = store.put("test", PDF, "transport-probe.pdf")
    adapter._client.uncertain = True
    with pytest.raises(AmbiguousWriteError):
        adapter.send_document("42", entry.path, entry.info, idempotency_key="uncertain")
    with pytest.raises(AmbiguousWriteError, match="unresolved"):
        adapter.send_document("42", entry.path, entry.info, idempotency_key="uncertain")
    adapter._client.raw.pop("sending_state")
    result = adapter.send_document("42", entry.path, entry.info, idempotency_key="uncertain")
    assert result.replayed and result.message.message_id == "100"
    assert len([m for m, _ in adapter._client.calls if m == "sendMessage"]) == 1


def test_file_failures_redact_logs(adapter, store, caplog):
    entry = store.put("test", PDF, "transport-probe.pdf")
    def fail(*args, **kwargs):
        raise RuntimeError("https://files.oaiusercontent.com/sensitive?token=secret")
    adapter._client.call_method = fail
    with caplog.at_level(logging.INFO), pytest.raises(AmbiguousWriteError):
        adapter.send_document("42", entry.path, entry.info, idempotency_key="failure")
    assert "secret" not in caplog.text and "sensitive" not in caplog.text and str(entry.path) not in caplog.text


class ServiceAdapter:
    account = "test"
    def __init__(self):
        self.started = self.closed = self.sent = 0
    def start(self):
        self.started += 1
    def close(self):
        self.closed += 1
    def get_saved_messages(self):
        return self.get_chat("42")
    def get_chat(self, id):
        return Chat("test", id, ChatKind.PRIVATE, "Saved Messages" if id == "42" else "Other", None, 0, None, None)
    def search_chats(self, query, **kwargs):
        return (self.get_chat("42"), self.get_chat("43"))
    def send_document(self, *args, **kwargs):
        self.sent += 1
        raise RuntimeError("must not be reached")


def test_service_checks_accounts_and_recipients_before_mutation(store, monkeypatch):
    adapter = ServiceAdapter()
    service = TelegramService(lambda account: adapter)
    files = FileService(service, store)
    monkeypatch.setattr(file_service, "_download", lambda *args, **kwargs: PDF)
    with pytest.raises(PolicyDeniedError):
        files.upload(NATIVE, account="other")
    received = files.upload(NATIVE, account="test", expected_sha256=SHA)
    with pytest.raises(PolicyDeniedError):
        files.send_file(NATIVE, "offpolicy", chat_id="43", account="test")
    assert adapter.sent == 0 and adapter.started == adapter.closed


def test_native_upload_and_export_integrity(store, monkeypatch):
    service = TelegramService(lambda account: ServiceAdapter())
    files = FileService(service, store)
    monkeypatch.setattr(file_service, "_download", lambda *args, **kwargs: PDF)
    item = files.upload(NATIVE, account="test", expected_sha256=SHA)
    assert item["status"] == "received_and_verified" and item["sha256"] == SHA
    with pytest.raises(FileError, match="pending"):
        files.exported("test", item["file_handle"])
    result = files.publish("test", item["file_handle"], NATIVE)
    assert result["file_uri"] == NATIVE
    assert files.exported("test", item["file_handle"])["sha256"] == SHA
    monkeypatch.setattr(file_service, "_download", lambda *args, **kwargs: PDF + b"altered")
    with pytest.raises(FileError, match="integrity"):
        files.publish("test", item["file_handle"], NATIVE)


@pytest.mark.parametrize("value", ["/tmp/synthetic.pdf", "https://drive.google.com/x", {}, {**NATIVE, "file_id": "\n"}])
def test_native_input_rejects_nontransport_values(store, value):
    files = FileService(TelegramService(), store)
    with pytest.raises(FileError):
        files.upload(value, account="test")


def test_native_url_security_retained(store):
    files = FileService(TelegramService(), store)
    for url in ("http://files.oaiusercontent.com/x", "https://user:password@public.example/x",
                "https://public.example:444/x", "file:///tmp/x", "https://127.0.0.1/x"):
        with pytest.raises(FileError, match="download_rejected"):
            files.upload({**NATIVE, "download_url": url}, account="test")


def test_full_mcp_schemas_hidden_bytes_and_card(store, monkeypatch):
    async def run():
        service = TelegramService(lambda account: ServiceAdapter())
        server = create_server(service, file_probe=False)
        files = FileService(service, store)
        register_file_tools(server, service, files)
        monkeypatch.setattr(file_service, "_download", lambda *args, **kwargs: PDF)
        async with Client(server) as client:
            listed = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert FILE_TOOLS <= listed.keys()
            assert "telegram_file_probe_receive" not in listed
            descriptor = listed["telegram_upload_file"]
            assert descriptor.meta["openai/fileParams"] == ["file"]
            schema = descriptor.input_schema["properties"]["file"]
            assert set(schema["properties"]) == {"file_id", "download_url", "file_name", "mime_type"}
            assert set(schema["required"]) == {"download_url", "file_id"}
            assert listed["telegram_file_bytes"].meta["ui"]["visibility"] == ["app"]
            assert listed["telegram_send_document"].annotations.read_only_hint is False
            send = listed["telegram_send_document"]
            assert send.meta["openai/fileParams"] == ["file"]
            assert "file" in send.input_schema["required"]
            assert "file_handle" not in send.input_schema["properties"]
            assert set(send.input_schema["properties"]["file"]["properties"]) == {"file_id", "download_url", "file_name", "mime_type"}
            received = await client.call_tool("telegram_upload_file", {"file": NATIVE, "account": "test", "expected_sha256": SHA})
            assert not received.is_error
            handle = received.structured_content["file_handle"]
            result = await client.call_tool("telegram_file_bytes", {"file_handle": handle, "account": "test"})
            assert not result.is_error and result.meta["fileChunk"]["sha256"] == SHA
            assert "base64" not in str(result.content) and "JVBER" not in str(result.content)
            offaccount = await client.call_tool("telegram_file_bytes", {"file_handle": handle, "account": "personal"})
            assert offaccount.is_error and "base64" not in str(offaccount)
            bad_offset = await client.call_tool("telegram_file_bytes", {"file_handle": handle, "account": "test", "offset": 1})
            assert bad_offset.is_error
            invalid = await client.call_tool("telegram_upload_file", {"file": "/private/path.pdf"})
            assert invalid.is_error and "/private/path.pdf" not in str(invalid)
            legacy = await client.read_resource("ui://telegram/files.html")
            resource = await client.read_resource(UI_URI)
            preceding = await client.read_resource("ui://telegram/files-v2.html")
            assert legacy.contents[0].text == preceding.contents[0].text == resource.contents[0].text
            assert legacy.contents[0].mime_type == "text/html;profile=mcp-app"
            assert legacy.contents[0].meta["ui"]["csp"] == {"connectDomains": [], "resourceDomains": []}
            assert "uploadFile" in resource.contents[0].text and "console.log" not in resource.contents[0].text
            exported = await client.call_tool("telegram_publish_file", {"file_handle": handle, "file": NATIVE, "account": "test"})
            assert not exported.is_error and exported.structured_content["status"] == "native_export_verified"
    asyncio.run(run())


def test_full_flag_replaces_diagnostics():
    async def run():
        async with Client(create_server(files=True, file_probe=True)) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert FILE_TOOLS <= names and len(names) == 17
            assert not any("probe" in name for name in names)
    asyncio.run(run())


def test_dns_deadline_without_provider_origin_allowlist(monkeypatch):
    def slow(host):
        time.sleep(0.1)
        return "8.8.8.8"
    monkeypatch.setattr(transport, "_public_address", slow)
    before = time.monotonic()
    with pytest.raises(transport.ProbeError, match="timeout"):
        transport._resolve_public_address("files.oaiusercontent.com", 0.01)
    assert time.monotonic() - before < 0.09
    url = "https://sdmntprwestus2.oaiusercontent.com/synthetic"
    with pytest.raises(transport.ProbeError, match="rejected"):
        transport._validate_url(url)  # Diagnostic stays at the approved hosts.
    assert transport._validate_url(url, allowed_hosts=None)[0] == "sdmntprwestus2.oaiusercontent.com"
    assert transport._validate_url("https://other.example/x", allowed_hosts=None)[0] == "other.example"


@pytest.mark.parametrize("reason", ["incomplete", "wrong_id", "oversize", "symlink", "http_error"])
def test_download_errors_cleanup_and_redaction(adapter, tmp_path, reason):
    client = adapter._client
    original = client.call_method
    def call(method, params=None):
        if method != "downloadFile":
            return original(method, params)
        if reason == "http_error":
            raise RuntimeError("https://files.oaiusercontent.com/sensitive?token=secret")
        result = original(method, params)
        if reason == "incomplete":
            result.update["local"]["is_downloading_completed"] = False
        elif reason == "wrong_id":
            result.update["id"] = 8
        elif reason == "oversize":
            client.download_path.write_bytes(b"a" * (MAX_BYTES + 1))
        elif reason == "symlink":
            outside = tmp_path / "outside.pdf"
            outside.write_bytes(PDF)
            client.download_path.unlink()
            client.download_path.symlink_to(outside)
        return result
    client.call_method = call
    item = adapter._normalize_message(client.raw).attachments[0]
    with pytest.raises(FileError) as error:
        adapter.download_attachment("42", "100", item.attachment_id)
    assert "secret" not in str(error.value)
    assert [m for m, _ in client.calls][-2:] == ["cancelDownloadFile", "deleteFile"]
    assert not adapter._idempotency.pending_downloads("test")


def test_failed_cleanup_is_durable_and_blocks_new_download(adapter):
    client = adapter._client
    original = client.call_method
    def call(method, params=None):
        if method in {"cancelDownloadFile", "deleteFile"}:
            raise RuntimeError("cleanup failed")
        return original(method, params)
    client.call_method = call
    item = adapter._normalize_message(client.raw).attachments[0]
    with pytest.raises(FileError, match="cleanup_required"):
        adapter.download_attachment("42", "100", item.attachment_id)
    assert adapter._idempotency.pending_downloads("test") == [7]
    with pytest.raises(FileError, match="cleanup_required"):
        adapter.download_attachment("42", "100", item.attachment_id)
    assert len([m for m, _ in client.calls if m == "downloadFile"]) == 1
    client.call_method = original
    adapter.download_attachment("42", "100", item.attachment_id)
    assert not adapter._idempotency.pending_downloads("test")


def test_native_http_body_length_and_limits(monkeypatch):
    from test_file_probe import FakeResponse, fake_connection
    for headers, body, succeeds in [({"Content-Length": "664"}, PDF, True),
                                    ({"Content-Length": "665"}, PDF, False),
                                    ({"Content-Length": str(MAX_BYTES + 1)}, PDF, False),
                                    ({"Content-Encoding": "gzip"}, PDF, False)]:
        response = FakeResponse(headers=headers, data=body)
        connections = fake_connection(monkeypatch, response)
        value = transport.ChatGPTFile(**NATIVE)
        if succeeds:
            assert transport._download(value, max_bytes=MAX_BYTES, expected_size=None) == PDF
        else:
            with pytest.raises(transport.ProbeError):
                transport._download(value, max_bytes=MAX_BYTES, expected_size=None)
        assert connections[0].closed


def test_caption_limit_before_reservation(adapter, store):
    entry = store.put("test", PDF, "transport-probe.pdf")
    with pytest.raises(FileError, match="caption_limit"):
        adapter.send_document("42", entry.path, entry.info, caption="😀" * 513, idempotency_key="caption")
    assert not adapter._client.calls


def test_missing_final_id_never_retries(adapter, store):
    entry = store.put("test", PDF, "transport-probe.pdf")
    def fail(*args, **kwargs):
        raise RuntimeError("network failure before local ID")
    adapter._client.call_method = fail
    with pytest.raises(AmbiguousWriteError):
        adapter.send_document("42", entry.path, entry.info, idempotency_key="no-id")
    assert adapter._idempotency.document_evidence("test", "no-id") is None
    adapter._client.call_method = lambda *args, **kwargs: pytest.fail("blind network retry")
    with pytest.raises(AmbiguousWriteError, match="unresolved"):
        adapter.send_document("42", entry.path, entry.info, idempotency_key="no-id")


def test_real_wrapper_ok_without_update_is_success(adapter):
    from telegram.client import AsyncResult
    result=AsyncResult(None)
    result.parse_update({"@type":"ok"})
    assert result.update is None and result.ok_received
    assert adapter._await(result,"attachment_cleanup")=={"@type":"ok"}


def test_attachment_id_survives_tdlib_file_id_changes(adapter):
    raw=raw_document(file_id=7)
    raw['content']['document']['document']['remote']={'unique_id':'stable-remote-identity'}
    first=adapter._normalize_message(raw).attachments[0]
    raw['content']['document']['document']['id']=999
    assert adapter._normalize_message(raw).attachments[0].attachment_id==first.attachment_id


def test_staged_input_paths_are_account_owned_only(adapter, store):
    entry=store.put('test',PDF,'transport-probe.pdf')
    client=adapter._client
    original=client.call_method
    def call(method,params=None):
        if method=='downloadFile':
            return Result({'id':7,'local':{'path':str(entry.path),'is_downloading_completed':True}})
        return original(method,params)
    client.call_method=call
    attachment=adapter._normalize_message(client.raw).attachments[0]
    for account in ('test','personal'):
        if account=='test':
            info,data=adapter.download_attachment('42','100',attachment.attachment_id,
                staged_reader=lambda path:store.read_owned_path(account,path))
            assert data==PDF and info.sha256==SHA
        else:
            with pytest.raises(FileError,match='path'):
                adapter.download_attachment('42','100',attachment.attachment_id,
                    staged_reader=lambda path:store.read_owned_path(account,path))
    assert entry.path.exists()

@pytest.mark.parametrize('kind,field,extension', [
    ('messageVideo','video','.mp4'), ('messageAudio','audio','.mp3'),
    ('messageAnimation','animation','.mp4'), ('messageVoiceNote','voice_note','.ogg'),
    ('messageVideoNote','video_note','.mp4'), ('messageSticker','sticker','.webp'),
])
def test_media_attachment_selection(adapter, kind, field, extension):
    raw = raw_document()
    file_field = 'voice' if kind == 'messageVoiceNote' else field
    raw['content'] = {'@type': kind, field: {file_field: {'id': 7, 'size': 123}}}
    item = adapter._normalize_message(raw).attachments[0]
    assert item.file_name.endswith(extension)
    assert item.size_bytes == 123 and item.chat_id == '42' and item.message_id == '100'
    raw['chat_id'] = 43
    assert adapter._normalize_message(raw).attachments[0].attachment_id != item.attachment_id


@pytest.mark.parametrize('failure', [False, True])
def test_direct_send_cleans_staging_on_success_and_uncertainty(store, monkeypatch, failure):
    from telegram_core.models import WriteResult
    adapter = ServiceAdapter()
    def send(chat_id, path, info, **kwargs):
        adapter.sent += 1
        assert chat_id == '42' and path.read_bytes() == PDF
        assert info.sha256 == SHA and kwargs['idempotency_key'] == 'stable-key'
        if failure:
            raise AmbiguousWriteError('send_state_unknown')
        return WriteResult(Message.from_dict({
            'account':'test','chat_id':'42','message_id':'100','sender_id':None,
            'date':'2026-10-09','text':'','content_type':'messageDocument',
            'is_outgoing':True,'reply_to_message_id':None}), False)
    adapter.send_document = send
    monkeypatch.setattr(file_service, '_download', lambda *args, **kwargs: PDF)
    files = FileService(TelegramService(lambda account: adapter), store)
    if failure:
        with pytest.raises(AmbiguousWriteError):
            files.send_file(NATIVE, 'stable-key', chat_id='42', account='test')
    else:
        result = files.send_file(NATIVE, 'stable-key', chat_id='42', account='test')
        assert result['status'] == 'sent_and_confirmed' and result['sha256'] == SHA
        assert 'file_handle' not in result
    assert adapter.sent == 1 and not list(store.root.iterdir())
    assert adapter.started == adapter.closed


def test_direct_send_resolves_before_fetching_bytes(store, monkeypatch):
    adapter = ServiceAdapter()
    files = FileService(TelegramService(lambda account: adapter), store)
    def forbidden(*args, **kwargs):
        raise AssertionError('must resolve recipient first')
    monkeypatch.setattr(file_service, '_download', forbidden)
    assert files.send_file(NATIVE, 'stable-key', chat_query='ambiguous', account='test')['status'] != 'sent_and_confirmed'
    with pytest.raises(PolicyDeniedError):
        files.send_file(NATIVE, 'stable-key', chat_id='43', account='test')
    assert adapter.sent == 0 and not list(store.root.iterdir())


def test_direct_native_send_retry_after_staging_cleanup(adapter, store, monkeypatch):
    monkeypatch.setattr(adapter, 'start', lambda: None)
    monkeypatch.setattr(adapter, 'close', lambda: None)
    chat = Chat('test', '42', ChatKind.PRIVATE, 'Saved Messages', None, 0, None, None)
    monkeypatch.setattr(adapter, 'get_chat', lambda chat_id: chat)
    monkeypatch.setattr(adapter, 'get_saved_messages', lambda: chat)
    monkeypatch.setattr(file_service, '_download', lambda *args, **kwargs: PDF)
    files = FileService(TelegramService(lambda account: adapter), store)
    first = files.send_file(NATIVE, 'direct-retry', chat_id='42', account='test')
    assert not list(store.root.iterdir())
    second = files.send_file(NATIVE, 'direct-retry', chat_id='42', account='test')
    assert not list(store.root.iterdir())
    assert second['replayed'] and first['message']['message_id'] == second['message']['message_id']
    assert sum(method == 'sendMessage' for method, _ in adapter._client.calls) == 1


def test_native_download_failure_shape_does_not_expose_url(monkeypatch):
    def fail(*args, **kwargs):
        raise transport.ProbeError('probe_url_rejected: secret_url_should_never_escape')
    monkeypatch.setattr(file_service, '_download', fail)
    value = {**NATIVE, 'download_url':'https://unapproved.example/private?token=secret'}
    with pytest.raises(FileError) as error:
        file_service.native_bytes(value)
    result = str(error.value)
    assert 'reason=probe_url_rejected' in result
    assert '"hostname":"unapproved.example"' in result and '"scheme":"https"' in result
    assert 'private' not in result and 'secret' not in result and 'https://' not in result


def test_native_download_failure_unknown_error_is_redacted(monkeypatch):
    def fail(*args, **kwargs):
        raise transport.ProbeError('https://files.oaiusercontent.com/secret?token=secret')
    monkeypatch.setattr(file_service, '_download', fail)
    with pytest.raises(FileError) as error:
        file_service.native_bytes(NATIVE)
    assert 'reason=probe_download_failed' in str(error.value)
    assert 'secret' not in str(error.value) and 'sensitive' not in str(error.value)


@pytest.mark.parametrize('host', [
    'oaisdmntprnortheu.blob.core.windows.net',
    'oaisdmntprdenmarkeast.blob.core.windows.net',
])
def test_widget_export_origins_without_provider_allowlist(host):
    allowed = None
    assert transport._validate_url('https://' + host + '/synthetic', allowed_hosts=allowed)[0] == host
    for url in ('http://' + host + '/synthetic',
                'https://user@' + host + '/synthetic',
                'https://' + host + ':444/synthetic'):
        with pytest.raises(transport.ProbeError):
            transport._validate_url(url, allowed_hosts=allowed)
    # The historical diagnostic's narrower default origins stay untouched.
    with pytest.raises(transport.ProbeError):
        transport._validate_url('https://' + host + '/synthetic')


@pytest.mark.parametrize('address', ['127.0.0.1', '192.0.2.1', '169.254.169.254', '::1'])
def test_native_transport_rejects_internal_network_without_hostname_allowlist(monkeypatch, address):
    monkeypatch.setattr(transport.socket, 'getaddrinfo', lambda *args, **kwargs:
        [(2, 1, 6, '', (address, 443))])
    with pytest.raises(FileError, match='probe_private_address_rejected'):
        file_service.native_bytes({**NATIVE, 'download_url':'https://new-storage.example/synthetic'})


@pytest.mark.parametrize("outcome", ["missing", "exists", "timeout", "other_error"])
def test_legacy_cleanup_requires_confirmed_absence(adapter, outcome, tmp_path):
    from telegram_core.idempotency import IdempotencyStore
    adapter._idempotency = IdempotencyStore(tmp_path / "isolated.sqlite")
    client = adapter._client
    original = client.call_method
    adapter._idempotency.track_download("test", 999)
    with adapter._idempotency._connect() as connection:
        connection.execute("INSERT INTO attachment_downloads (account, file_id) VALUES (?, ?)", ("test", 999))
    calls = []
    def call(method, params=None):
        calls.append((method, params))
        if method == "getFile":
            if outcome == "timeout":
                class TimeoutResult:
                    def wait(self, **kwargs):
                        raise TimeoutError()
                return TimeoutResult()
            if outcome in {"missing", "other_error"}:
                class ErrorResult:
                    error = True
                    error_info = {"code": 404 if outcome == "missing" else 500, "message": "Not Found"}
                    update = None
                    def wait(self, **kwargs): pass
                return ErrorResult()
            return Result({"@type": "file", "id": 999})
        return original(method, params)
    client.call_method = call
    item = adapter._normalize_message(client.raw).attachments[0]
    if outcome == "missing":
        for _ in range(2):
            info, data = adapter.download_attachment("42", "100", item.attachment_id)
            assert data == PDF
        assert not adapter._idempotency.pending_downloads("test")
        # Reopening does not resurrect the migrated legacy row.
        from telegram_core.idempotency import IdempotencyStore
        assert not IdempotencyStore(tmp_path / "isolated.sqlite").pending_downloads("test")
    else:
        with pytest.raises(FileError, match="cleanup_required"):
            adapter.download_attachment("42", "100", item.attachment_id)
        assert adapter._idempotency.pending_downloads("test") == [999]
    assert not any(m in {"deleteFile", "cancelDownloadFile"} and p["file_id"] == 999 for m, p in calls)


@pytest.mark.parametrize("reason", [None, "probe_url_rejected", "probe_private_address_rejected", "probe_download_http_error"])
def test_native_publish_diagnostics_are_redacted(store, monkeypatch, caplog, reason):
    files = FileService(TelegramService(), store)
    item = store.put("test", PDF, "private-name.pdf")
    value = {**NATIVE, "download_url": "https://confirmed.example/private-path?token=private-token", "file_id": "private-file-id"}
    def download(*args, **kwargs):
        assert kwargs["allowed_hosts"] is None
        if reason:
            raise transport.ProbeError(reason)
        return PDF
    monkeypatch.setattr(file_service, "_download", download)
    with caplog.at_level(logging.INFO):
        if reason:
            with pytest.raises(FileError): files.publish("test", item.handle, value)
        else:
            files.publish("test", item.handle, value)
    assert "native_export_publish_started" in caplog.text
    assert "native_export_publish_staged" in caplog.text
    assert "confirmed.example" in caplog.text
    assert ("native_export_publish_failed" if reason else "native_export_publish_verified") in caplog.text
    if reason: assert reason in caplog.text
    for secret in ["private-path", "private-token", "private-file-id", "private-name.pdf", item.handle]:
        assert secret not in caplog.text


def test_download_reuse_is_account_bound_and_renews_ttl(store):
    from concurrent.futures import ThreadPoolExecutor
    def put(_):
        return store.put('test', PDF, 'same.pdf', reuse=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        entries = list(pool.map(put, range(34)))
    assert len({e.handle for e in entries}) == 1
    assert entries[-1].expires_at >= entries[0].expires_at
    assert len(list(store.root.iterdir())) == 1
    other = store.put('personal', PDF, 'same.pdf', reuse=True)
    upload = store.put('test', PDF, 'same.pdf')
    assert len({other.handle, upload.handle, entries[0].handle}) == 3


def test_direct_image_content_17_and_repeat(store):
    import base64
    from concurrent.futures import ThreadPoolExecutor
    adapter = ServiceAdapter()
    def attachment(chat_id, message_id, attachment_id, **kwargs):
        data = b'\xff\xd8\xff' + message_id.encode() * 100
        return verify_file(data, f'photo-{message_id}.jpg', 'image/jpeg'), data
    adapter.download_attachment = attachment
    service = TelegramService(lambda account: adapter)
    files = FileService(service, store)
    async def run():
        server = create_server(service, file_probe=False)
        register_file_tools(server, service, files)
        async with Client(server) as client:
            descriptor = next(t for t in (await client.list_tools()).tools if t.name == 'telegram_download_attachment')
            assert descriptor.annotations.read_only_hint is False
            for _ in range(2):
                for index in range(17):
                    result = await client.call_tool('telegram_download_attachment', {
                        'chat_id': '42', 'message_id': str(index), 'attachment_id': 'selected', 'account': 'test'})
                    assert not result.is_error
                    image = next(c for c in result.content if c.type == 'image')
                    received = base64.b64decode(image.data)
                    assert received == attachment('42', str(index), 'selected')[1]
                    assert hashlib.sha256(received).hexdigest() == result.structured_content['sha256']
                    assert result.structured_content['image_content_included']
    asyncio.run(run())
    assert len(list(store.root.iterdir())) == 17
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda i: files.download('42', str(i % 17), 'selected', account='test'), range(34)))
    assert len({r['file_handle'] for r in results}) == 17
    assert len(list(store.root.iterdir())) == 17


def test_download_recovers_after_failure_and_releases_slot(store, monkeypatch):
    adapter = ServiceAdapter()
    slots = __import__('threading').BoundedSemaphore(1)
    monkeypatch.setattr(file_service, '_TELEGRAM_DOWNLOAD_SLOTS', slots)
    files = FileService(TelegramService(lambda account: adapter), store)
    def fail(*args, **kwargs):
        raise FileError('attachment_download_failed')
    adapter.download_attachment = fail
    with pytest.raises(FileError):
        files.download('42', '100', 'selected', account='test')
    assert not list(store.root.iterdir())
    adapter.download_attachment = lambda *a, **kw: (verify_file(PDF, 'probe.pdf'), PDF)
    assert files.download('42', '100', 'selected', account='test')['sha256'] == SHA
    assert slots.acquire(blocking=False)
    slots.release()


def test_capacity_is_operational_tool_result():
    from telegram_mcp.file_tools import safe
    def fail():
        raise FileError('local_file_storage_byte_capacity')
    result = safe(fail)
    assert result.is_error and 'telegram_mcp' in result.content[0].text
    assert 'INVALID_ARGUMENT' not in str(result)

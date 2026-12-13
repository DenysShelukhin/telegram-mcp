"""Policy-gated files; native transport and Telegram are separate boundaries."""
from __future__ import annotations

import json
import logging
import threading
from typing import Any

from pydantic import ValidationError
from telegram_core.config import DEFAULT_ACCOUNT_ALIAS
from telegram_core.files import FileError, MAX_BYTES

from .file_probe import ChatGPTFile, MAX_FILE_ID_LENGTH, ProbeError, _download, _url_shape
from .file_store import FileStore
from .policy import Capability
from .service import TelegramService, _require_one_chat_selector, _resolve_chat_selector

logger = logging.getLogger(__name__)

_DOWNLOAD_SLOTS = threading.BoundedSemaphore(2)
_TELEGRAM_DOWNLOAD_SLOTS = threading.BoundedSemaphore(2)
# Full file transport follows the native ChatGPT file reference without a
# provider hostname allowlist. Public DNS/IP validation and pinned TLS remain.



def native_bytes(value: Any) -> tuple[ChatGPTFile, bytes]:
    try:
        file = ChatGPTFile.model_validate(value)
    except ValidationError:
        raise FileError("native_file_object_required") from None
    if (not file.file_id.strip() or len(file.file_id) > MAX_FILE_ID_LENGTH
            or any(ord(c) < 32 or ord(c) == 127 for c in file.file_id)):
        raise FileError("native_file_reference_invalid")
    if not _DOWNLOAD_SLOTS.acquire(blocking=False):
        raise FileError("native_file_transfer_busy")
    try:
        return file, _download(file, max_bytes=MAX_BYTES, expected_size=None, timeout=30,
                               allowed_hosts=None)
    except ProbeError as error:
        # Only our fixed downloader codes and the redacted URL shape may leave
        # this boundary. Never copy network exceptions or signed access URLs.
        known = {"probe_url_rejected", "probe_dns_failed", "probe_private_address_rejected",
                 "probe_download_timeout", "probe_redirect_rejected", "probe_download_http_error",
                 "probe_content_encoding_rejected", "probe_size_mismatch", "probe_download_failed",
                 "probe_dns_busy"}
        reason = str(error).split(":", 1)[0]
        if reason not in known:
            reason = "probe_download_failed"
        raise FileError("native_file_download_rejected_or_failed; reason=" + reason
                        + "; transport_shape=" + json.dumps(_url_shape(file.download_url),
                                                            separators=(",", ":"))) from None
    finally:
        _DOWNLOAD_SLOTS.release()


class FileService:
    def __init__(self, telegram: TelegramService, store: FileStore | None = None) -> None:
        self.telegram = telegram
        self.store = store or FileStore()

    def upload(self, file: Any, *, file_name: str | None = None, expected_sha256: str | None = None,
               account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, object]:
        self.telegram._policy.require(account, Capability.READ)
        native, data = native_bytes(file)
        entry = self.store.put(account, data, file_name or native.file_name or "file.bin", native.mime_type, expected_sha256)
        return {"status": "received_and_verified", **entry.to_dict()}

    def download(self, chat_id: str, message_id: str, attachment_id: str,
                 *, account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, object]:
        self.telegram._policy.require(account, Capability.READ)
        if not _TELEGRAM_DOWNLOAD_SLOTS.acquire(timeout=5):
            raise FileError("local_attachment_transfer_busy")
        try:
            with self.telegram._adapter(account, Capability.READ) as adapter:
                info, data = adapter.download_attachment(chat_id, message_id, attachment_id,
                    staged_reader=lambda path: self.store.read_owned_path(account, path))
            entry = self.store.put(account, data, info.file_name, info.mime_type, info.sha256, reuse=True)
            return {"status": "bytes_verified_pending_chatgpt_export", **entry.to_dict()}
        finally:
            _TELEGRAM_DOWNLOAD_SLOTS.release()

    def send_file(self, file: Any, idempotency_key: str, *, caption: str = "",
                  chat_id: str | None = None, chat_query: str | None = None,
                  file_name: str | None = None, expected_sha256: str | None = None,
                  account: str = DEFAULT_ACCOUNT_ALIAS) -> dict[str, object]:
        """One native input -> one confirmed send; staging never escapes to the caller."""
        _require_one_chat_selector(chat_id, chat_query)
        with self.telegram._adapter(account, Capability.SEND) as adapter:
            chat, error = _resolve_chat_selector(adapter, chat_id, chat_query)
            if error is not None:
                return error
            assert chat is not None
            self.telegram._require_write_destination(account, Capability.SEND, adapter, chat.chat_id)
            native, data = native_bytes(file)
            entry = self.store.put(account, data, file_name or native.file_name or "file.bin",
                                   native.mime_type, expected_sha256)
            try:
                with self.store.lease(account, entry.handle):
                    result = adapter.send_document(chat.chat_id, entry.path, entry.info,
                        caption=caption, idempotency_key=idempotency_key,
                        staged_reader=lambda path: self.store.read_owned_path(account, path))
                    return {"status": "sent_and_confirmed", **entry.info.to_dict(), **result.to_dict()}
            finally:
                self.store.discard(account, entry.handle)

    def publish(self, account: str, handle: str, file: Any) -> dict[str, object]:
        self.telegram._policy.require(account, Capability.READ)
        # A native upload is accepted only if its actual bytes match the staged
        # artifact. A client-supplied file id or URL alone cannot confirm export.
        shape = _url_shape(file.get("download_url") if isinstance(file, dict) else None)
        logger.info("native_export_publish_started account=%s transport_shape=%s", account,
                    json.dumps(shape, separators=(",", ":")))
        try:
            return self._publish_verified(account, handle, file)
        except FileError as error:
            # FileError codes here are fixed; never log raw input/exception text.
            code = str(error).split(";", 1)[0].split(":", 1)[0]
            known = {"native_file_object_required", "native_file_reference_invalid", "native_file_transfer_busy",
                     "native_file_download_rejected_or_failed", "native_export_integrity_mismatch",
                     "file_handle_missing_or_expired"}
            reason = str(error).split("reason=", 1)[-1].split(";", 1)[0] if "reason=" in str(error) else "none"
            reasons = {"probe_url_rejected", "probe_dns_failed", "probe_private_address_rejected",
                       "probe_download_timeout", "probe_redirect_rejected", "probe_download_http_error",
                       "probe_content_encoding_rejected", "probe_size_mismatch", "probe_download_failed", "probe_dns_busy"}
            logger.info("native_export_publish_failed account=%s code=%s reason=%s", account,
                        code if code in known else "file_operation_failed", reason if reason in reasons else "none")
            raise

    def _publish_verified(self, account: str, handle: str, file: Any) -> dict[str, object]:
        with self.store.lease(account, handle) as (entry, data):
            logger.info("native_export_publish_staged account=%s size_bytes=%d", account, entry.info.size_bytes)
            native, returned = native_bytes(file)
            if returned != data:
                raise FileError("native_export_integrity_mismatch")
            reference = {"download_url": native.download_url, "file_id": native.file_id,
                         "file_name": entry.info.file_name, "mime_type": entry.info.mime_type}
            self.store.native_refs[handle] = reference
            logger.info("native_export_publish_verified account=%s", account)
            return {"status": "native_export_verified", **entry.to_dict(), "file_uri": reference}

    def exported(self, account: str, handle: str) -> dict[str, object]:
        self.telegram._policy.require(account, Capability.READ)
        with self.store.lease(account, handle) as (entry, _):
            reference = self.store.native_refs.get(handle)
            if reference is None:
                raise FileError("native_export_pending: use the file card to export to ChatGPT")
            return {"status": "native_export_verified", **entry.to_dict(), "file_uri": reference}

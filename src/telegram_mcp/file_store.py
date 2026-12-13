"""Private bounded staging. Handles are account-bound, never server paths."""
from __future__ import annotations

import atexit
import secrets
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterator

from telegram_core.files import FileError, VerifiedFile, read_trusted_file, verify_file

TTL_SECONDS = 600
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_ACCOUNT_BYTES = 32 * 1024 * 1024
# Charge at least one filesystem block per entry to bound tiny-file metadata too.
MIN_ENTRY_BYTES = 4096


@dataclass(frozen=True, slots=True)
class StoredFile:
    account: str
    handle: str
    info: VerifiedFile
    expires_at: float
    path: Path

    def to_dict(self) -> dict[str, object]:
        return {"account": self.account, "file_handle": self.handle, **self.info.to_dict(),
                "expires_in_seconds": max(0, int(self.expires_at - time.monotonic()))}


class FileStore:
    def __init__(self, *, ttl: int = TTL_SECONDS, janitor: bool = True) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="telegram-files-"))
        self.ttl = ttl
        self._entries: dict[str, StoredFile] = {}
        self.native_refs: dict[str, dict[str, str]] = {}
        self._lock = threading.RLock()
        self._leases: dict[str, int] = {}
        self._stop = threading.Event()
        self._thread = None
        if janitor:
            self._thread = threading.Thread(target=self._clean_loop, daemon=True)
            self._thread.start()
        atexit.register(self.close)

    def _clean_loop(self) -> None:
        while not self._stop.wait(min(30, max(1, self.ttl))):
            self.cleanup()

    def cleanup(self) -> None:
        with self._lock:
            for key, entry in tuple(self._entries.items()):
                if entry.expires_at <= time.monotonic() and key not in self._leases:
                    shutil.rmtree(entry.path.parent)
                    del self._entries[key]
                    self.native_refs.pop(key, None)

    def put(self, account: str, data: bytes, file_name: str, mime_type: str = "",
            expected_sha256: str | None = None, *, reuse: bool = False) -> StoredFile:
        info = verify_file(data, file_name, mime_type, expected_sha256)
        with self._lock:
            self.cleanup()
            if reuse:
                for key, entry in tuple(self._entries.items()):
                    if entry.account == account and entry.info == info and entry.expires_at > time.monotonic():
                        # Validate retained bytes before reusing a handle; never
                        # let a changed staging file silently pass a retry.
                        with self.lease(account, key):
                            renewed = replace(entry, expires_at=time.monotonic() + self.ttl)
                            self._entries[key] = renewed
                            return renewed
            entries = list(self._entries.values())
            own = [item for item in entries if item.account == account]
            if (sum(max(item.info.size_bytes, MIN_ENTRY_BYTES) for item in entries) + max(len(data), MIN_ENTRY_BYTES) > MAX_TOTAL_BYTES
                    or sum(max(item.info.size_bytes, MIN_ENTRY_BYTES) for item in own) + max(len(data), MIN_ENTRY_BYTES) > MAX_ACCOUNT_BYTES):
                raise FileError("local_file_storage_byte_capacity")
            handle = secrets.token_hex(24)
            directory = self.root / handle
            path = directory / info.file_name
            try:
                directory.mkdir(mode=0o700)
                with path.open("xb") as stream:
                    path.chmod(0o600)
                    stream.write(data)
                entry = StoredFile(account, handle, info, time.monotonic() + self.ttl, path)
                self._entries[handle] = entry
                return entry
            except Exception:
                shutil.rmtree(directory, ignore_errors=True)
                raise FileError("file_storage_failed") from None

    @contextmanager
    def lease(self, account: str, handle: str) -> Iterator[tuple[StoredFile, bytes]]:
        # Pin the leased directory without serializing network I/O across accounts.
        with self._lock:
            self.cleanup()
            entry = self._entries.get(handle)
            if entry is None or entry.account != account or entry.expires_at <= time.monotonic():
                raise FileError("file_handle_missing_or_expired")
            self._leases[handle] = self._leases.get(handle, 0) + 1
        try:
            data = read_trusted_file(self.root, entry.path)
            verify_file(data, entry.info.file_name, entry.info.mime_type, entry.info.sha256)
            yield entry, data
        finally:
            with self._lock:
                self._leases[handle] -= 1
                if not self._leases[handle]:
                    del self._leases[handle]
                    current = self._entries.get(handle)
                    if current and current.expires_at <= time.monotonic():
                        self.discard(account, handle)

    def discard(self, account: str, handle: str) -> None:
        with self._lock:
            entry = self._entries.get(handle)
            if entry is not None and entry.account == account:
                if handle in self._leases:
                    self._entries[handle] = replace(entry, expires_at=0)
                    return
                shutil.rmtree(entry.path.parent)
                del self._entries[handle]
                self.native_refs.pop(handle, None)

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._entries.clear()
            self.native_refs.clear()
            shutil.rmtree(self.root, ignore_errors=True)

    def read_owned_path(self, account: str, path: Path) -> bytes:
        # TDLib may return the original inputFileLocal while the account's
        # staged upload is still alive. Only a live owned registry entry can
        # authorize this internal path, never its spelling or prefix alone.
        with self._lock:
            entry = next((item for item in self._entries.values()
                          if item.account == account and item.path == path), None)
            if entry is None:
                raise FileError("file_path_rejected")
            with self.lease(account, entry.handle) as (_, data):
                return data

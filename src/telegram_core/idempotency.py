"""Persistent write idempotency without storing Telegram message bodies."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import AmbiguousWriteError, IdempotencyConflictError


@dataclass(frozen=True, slots=True)
class Reservation:
    is_new: bool
    stored_result: dict[str, Any] | None = None


def payload_digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class IdempotencyStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=10000")
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS write_idempotency (
                    account TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'succeeded', 'ambiguous')),
                    result_json TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (account, operation, idempotency_key)
                )
                """
            )
            connection.execute("""CREATE TABLE IF NOT EXISTS document_evidence (
                account TEXT NOT NULL, idempotency_key TEXT NOT NULL, message_id TEXT NOT NULL,
                PRIMARY KEY(account, idempotency_key))""")
            connection.execute("""CREATE TABLE IF NOT EXISTS attachment_downloads (
                account TEXT NOT NULL, file_id INTEGER NOT NULL,
                PRIMARY KEY(account, file_id))""")
            connection.execute("""CREATE TABLE IF NOT EXISTS attachment_downloads_v2 (
                account TEXT NOT NULL, file_id INTEGER NOT NULL, chat_id TEXT,
                message_id TEXT, attachment_id TEXT, PRIMARY KEY(account, file_id))""")
            connection.execute("""INSERT OR IGNORE INTO attachment_downloads_v2 (account, file_id)
                SELECT account, file_id FROM attachment_downloads""")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def reserve(self, account: str, operation: str, key: str, digest: str) -> Reservation:
        if not key or len(key) > 128:
            raise ValueError("idempotency_key must contain 1..128 characters")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT payload_hash, status, result_json FROM write_idempotency
                   WHERE account = ? AND operation = ? AND idempotency_key = ?""",
                (account, operation, key),
            ).fetchone()
            if row is None:
                connection.execute(
                    """INSERT INTO write_idempotency
                       (account, operation, idempotency_key, payload_hash, status)
                       VALUES (?, ?, ?, ?, 'pending')""",
                    (account, operation, key, digest),
                )
                connection.commit()
                return Reservation(is_new=True)
            connection.commit()

        if row["payload_hash"] != digest:
            raise IdempotencyConflictError("Idempotency key was already used with a different payload")
        if row["status"] == "succeeded":
            return Reservation(is_new=False, stored_result=json.loads(row["result_json"]))
        raise AmbiguousWriteError(
            "A prior write with this idempotency key may have reached Telegram; inspect the chat before retrying"
        )

    def succeed(self, account: str, operation: str, key: str, result: dict[str, Any]) -> None:
        result_without_body = dict(result)
        result_without_body["text"] = None
        with self._connect() as connection:
            connection.execute(
                """UPDATE write_idempotency
                   SET status = 'succeeded', result_json = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE account = ? AND operation = ? AND idempotency_key = ? AND status = 'pending'""",
                (json.dumps(result_without_body, separators=(",", ":")), account, operation, key),
            )

    def mark_ambiguous(self, account: str, operation: str, key: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """UPDATE write_idempotency
                   SET status = 'ambiguous', updated_at = CURRENT_TIMESTAMP
                   WHERE account = ? AND operation = ? AND idempotency_key = ? AND status = 'pending'""",
                (account, operation, key),
            )

    def document_evidence(self, account: str, key: str, message_id: str | None = None) -> str | None:
        with self._connect() as connection:
            if message_id is not None:
                connection.execute("INSERT OR REPLACE INTO document_evidence VALUES (?, ?, ?)",
                                   (account, key, message_id))
                return message_id
            row = connection.execute("SELECT message_id FROM document_evidence WHERE account=? AND idempotency_key=?",
                                     (account, key)).fetchone()
            return row["message_id"] if row else None

    def reconcile_document(self, account: str, key: str, result: dict[str, Any]) -> None:
        metadata = dict(result)
        metadata["text"] = None
        with self._connect() as connection:
            connection.execute("""UPDATE write_idempotency SET status='succeeded', result_json=?,
                updated_at=CURRENT_TIMESTAMP WHERE account=? AND operation='send_document'
                AND idempotency_key=? AND status IN ('pending', 'ambiguous')""",
                (json.dumps(metadata, separators=(",", ":")), account, key))

    def pending_downloads(self, account: str) -> list[int]:
        with self._connect() as connection:
            return [int(row["file_id"]) for row in connection.execute(
                "SELECT file_id FROM attachment_downloads_v2 WHERE account=?", (account,))]

    def pending_download_details(self, account: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT file_id, chat_id, message_id, attachment_id FROM attachment_downloads_v2 WHERE account=?", (account,))]

    def track_download(self, account: str, file_id: int, *, complete: bool = False,
                       chat_id: str | None = None, message_id: str | None = None,
                       attachment_id: str | None = None) -> None:
        with self._connect() as connection:
            if complete:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("DELETE FROM attachment_downloads_v2 WHERE account=? AND file_id=?", (account, file_id))
                connection.execute("DELETE FROM attachment_downloads WHERE account=? AND file_id=?", (account, file_id))
            else:
                # At most one tracked download per account. Reclaim leftovers
                # before starting the next one, including after a process crash.
                connection.execute("BEGIN IMMEDIATE")
                count = connection.execute("SELECT COUNT(*) FROM attachment_downloads_v2 WHERE account=?", (account,)).fetchone()[0]
                if count:
                    connection.rollback()
                    raise ValueError("attachment_cleanup_required")
                connection.execute("""INSERT INTO attachment_downloads_v2
                    (account, file_id, chat_id, message_id, attachment_id) VALUES (?, ?, ?, ?, ?)""",
                    (account, file_id, chat_id, message_id, attachment_id))
                connection.commit()

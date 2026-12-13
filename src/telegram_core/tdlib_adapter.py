"""TDLib implementation of the transport-independent Telegram adapter."""

from __future__ import annotations

import getpass
import logging
import queue
import re
import sys
import threading
import time
from pathlib import Path
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .config import AccountConfig
from .errors import AmbiguousWriteError, NotAuthorizedError, TelegramOperationError
from .files import FileError, MAX_BYTES, VerifiedFile, read_trusted_file, verify_file
from .idempotency import IdempotencyStore, payload_digest
from .models import (
    AccountIdentity,
    Attachment,
    Chat,
    ChatKind,
    ChatPage,
    Message,
    MessagePage,
    RecentPrivateIncoming,
    RecentPrivateIncomingPage,
    WriteResult,
)

_SYSTEM_USER_IDS = {777000, 42777, 4240000}
_RECENT_PRIVATE_CHAT_SCAN_LIMIT = 100
_RECENT_PRIVATE_MESSAGE_SCAN_LIMIT = 50
_READ_READY_TIMEOUT_SECONDS = 5.0

logger = logging.getLogger(__name__)


class TdlibAdapter:
    def __init__(self, config: AccountConfig) -> None:
        self.config = config
        self.account = config.alias
        self._client: Any | None = None
        self._call_lock = threading.RLock()
        self._idempotency = IdempotencyStore(config.idempotency_db)
        self._client_started_at: float | None = None
        self._connection_ready = threading.Event()

    def _new_client(self) -> Any:
        from telegram.client import Telegram

        self.config.tdlib_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self.config.tdlib_dir.chmod(0o700)
        except OSError:
            pass
        return Telegram(
            api_id=self.config.api_id,
            api_hash=self.config.api_hash,
            phone=self.config.phone,
            database_encryption_key=self.config.database_encryption_key,
            files_directory=self.config.tdlib_dir,
            use_test_dc=self.config.use_test_dc,
            use_message_database=True,
            use_secret_chats=False,
            device_model="telegram-mcp-core",
            application_version="1.0.0rc4",
            system_version="container-linux",
            tdlib_verbosity=1,
        )

    def start(self) -> None:
        from telegram.client import AuthorizationState

        if self._client is not None:
            return
        self._client_started_at = time.monotonic()
        self._connection_ready.clear()
        logger.info("tdlib_client_start account=%s", self.account)
        client = self._new_client()
        self._client = client

        def connection_transition(update: dict[str, Any]) -> None:
            state = (update.get("state") or {}).get("@type", "unknown")
            if state == "connectionStateReady":
                self._connection_ready.set()
            else:
                self._connection_ready.clear()
            logger.info(
                "tdlib_connection_state account=%s state=%s elapsed_ms=%d",
                self.account,
                state,
                self._elapsed_since_client_start_ms(),
            )

        def new_message_arrived(update: dict[str, Any]) -> None:
            logger.info(
                "tdlib_message_update account=%s elapsed_ms=%d",
                self.account,
                self._elapsed_since_client_start_ms(),
            )

        client.add_update_handler("updateConnectionState", connection_transition)
        client.add_update_handler("updateNewMessage", new_message_arrived)
        try:
            state = client.login(blocking=False)
            if state != AuthorizationState.READY:
                raise NotAuthorizedError(
                    f"Account {self.account!r} is not authorized (state={state.value}); run the interactive auth command"
                )
            logger.info(
                "tdlib_authorization_ready account=%s elapsed_ms=%d",
                self.account,
                self._elapsed_since_client_start_ms(),
            )
            if not self._connection_ready.wait(timeout=_READ_READY_TIMEOUT_SECONDS):
                raise TelegramOperationError(
                    "TDLib did not reach connectionStateReady within "
                    f"{_READ_READY_TIMEOUT_SECONDS:g} seconds; retry the operation"
                )
            logger.info(
                "tdlib_read_ready account=%s state=connectionStateReady elapsed_ms=%d",
                self.account,
                self._elapsed_since_client_start_ms(),
            )
            logger.info("account_started account=%s", self.account)
        except Exception:
            self.close()
            raise

    def _elapsed_since_client_start_ms(self) -> int:
        if self._client_started_at is None:
            return 0
        return round((time.monotonic() - self._client_started_at) * 1000)

    def authorize_interactive(self, *, resend_code: bool = False, qr: bool = False) -> None:
        """Drive TDLib authorization from the local TTY, never through an API."""
        from telegram.client import AuthorizationState

        if resend_code and qr:
            raise ValueError("--resend-code and --qr cannot be used together")
        if self._client is not None:
            raise RuntimeError("Adapter is already started")
        client = self._new_client()
        self._client = client
        previous_state = "not_started"

        def log_transition(update: dict[str, Any]) -> None:
            nonlocal previous_state
            raw_state = (update.get("authorization_state") or {}).get("@type")
            if not raw_state:
                return
            current_state = _authorization_state_label(raw_state)
            logger.info(
                "authorization_state_transition account=%s previous=%s current=%s",
                self.account,
                previous_state,
                current_state,
            )
            previous_state = current_state

        client.add_update_handler("updateAuthorizationState", log_transition)
        resend_pending = resend_code
        last_reported_state: str | None = None
        try:
            if qr:
                try:
                    initial_state = client.login(blocking=False)
                except RuntimeError:
                    # python-telegram 2.x defines this enum member but doesn't
                    # include it in login()'s blocking states/actions. TDLib may
                    # restore it from the persistent database after cancellation.
                    initial_state = getattr(client, "authorization_state", None)
                    if initial_state != AuthorizationState.WAIT_OTHER_DEVICE_CONFIRMATION:
                        raise
                initial_label = _authorization_state_label(initial_state.value)
                logger.info("authorization_status account=%s status=%s", self.account, initial_label)
                if initial_state == AuthorizationState.READY:
                    logger.info("authorization_complete account=%s", self.account)
                    return
                if initial_state != AuthorizationState.WAIT_OTHER_DEVICE_CONFIRMATION:
                    self._request_qr_code_authentication()
                self._authorize_with_qr()
                return
            while True:
                state = client.login(blocking=False)
                state_label = _authorization_state_label(state.value)
                if state_label != last_reported_state:
                    logger.info("authorization_status account=%s status=%s", self.account, state_label)
                    last_reported_state = state_label
                if state == AuthorizationState.READY:
                    logger.info("authorization_complete account=%s", self.account)
                    return
                if state == AuthorizationState.WAIT_CODE:
                    code_delivery = self._get_code_delivery_info()
                    _print_code_delivery_info(code_delivery)
                    if resend_pending:
                        if code_delivery.next_delivery is None:
                            raise TelegramOperationError(
                                "Telegram does not currently offer another login-code delivery method"
                            )
                        if code_delivery.resend_timeout > 0:
                            raise TelegramOperationError(
                                "Telegram login-code resend is not available yet: "
                                f"{code_delivery.resend_timeout} seconds remaining; "
                                f"next delivery={code_delivery.next_delivery}"
                            )
                        self._resend_authentication_code()
                        resend_pending = False
                        print("Telegram accepted the resend request. Use the newly delivered code.", flush=True)
                        code_delivery = self._get_code_delivery_info()
                        _print_code_delivery_info(code_delivery)
                    code = input("Telegram login code (visible): ").strip()
                    if not code:
                        print("The code was empty; enter the code shown by Telegram.", flush=True)
                        continue
                    try:
                        client.send_code(code)
                    except RuntimeError as exc:
                        error_type = _safe_auth_error_type(exc)
                        logger.info(
                            "authorization_code_rejected account=%s error_type=%s",
                            self.account,
                            error_type,
                        )
                        print(f"Telegram rejected the code ({error_type}). Check it and try again.", flush=True)
                        continue
                    finally:
                        del code
                elif state == AuthorizationState.WAIT_PASSWORD:
                    if resend_pending:
                        raise NotAuthorizedError("Cannot resend a login code while Telegram is waiting for 2FA")
                    password = getpass.getpass("Telegram 2FA password (input hidden): ")
                    try:
                        client.send_password(password)
                    except RuntimeError as exc:
                        error_type = _safe_auth_error_type(exc)
                        logger.info(
                            "authorization_password_rejected account=%s error_type=%s",
                            self.account,
                            error_type,
                        )
                        print(f"Telegram rejected the 2FA password ({error_type}). Try again.", flush=True)
                        continue
                    finally:
                        del password
                elif state == AuthorizationState.WAIT_EMAIL_ADDRESS:
                    if resend_pending:
                        raise NotAuthorizedError("Cannot resend a login code while Telegram is waiting for email")
                    email = input("Telegram login email address: ").strip()
                    client.send_email_address(email)
                    del email
                elif state == AuthorizationState.WAIT_EMAIL_CODE:
                    if resend_pending:
                        self._resend_authentication_code()
                        resend_pending = False
                        print("Telegram accepted the email-code resend request.", flush=True)
                    email_code = getpass.getpass("Telegram email code (input hidden): ")
                    client.send_email_code(email_code)
                    del email_code
                elif state == AuthorizationState.WAIT_REGISTRATION:
                    raise NotAuthorizedError(
                        "Telegram reports that this phone has no account; This client will not create an account"
                    )
                else:
                    raise NotAuthorizedError(f"Unsupported authorization state: {state.value}")
        finally:
            self.close()

    def _request_qr_code_authentication(self) -> None:
        client = self._require_client()
        logger.info("qr_authentication_requested account=%s", self.account)
        result = client.call_method("requestQrCodeAuthentication", params={"other_user_ids": []})
        try:
            result.wait(timeout=self.config.request_timeout, raise_exc=False)
        except TimeoutError as exc:
            raise TelegramOperationError("Telegram QR authentication request timed out") from exc
        if result.error:
            error_type = _tdlib_error_type(result.error_info)
            raise TelegramOperationError(f"Telegram rejected QR authentication request (type={error_type})")
        if not result.ok_received:
            raise TelegramOperationError("Telegram returned no confirmation for the QR authentication request")

    def _authorize_with_qr(self) -> None:
        """Wait for QR confirmation, refreshing the terminal QR as TDLib rotates it."""
        transition_deadline = time.monotonic() + self.config.request_timeout
        last_state: str | None = None
        last_link: str | None = None
        while True:
            raw_state = self._get_raw_authorization_state()
            raw_type = raw_state.get("@type")
            state_label = _authorization_state_label(raw_type)
            if state_label != last_state:
                logger.info("authorization_status account=%s status=%s", self.account, state_label)
                last_state = state_label

            if raw_type == "authorizationStateReady":
                logger.info("authorization_complete account=%s", self.account)
                print("Telegram QR authorization confirmed.", flush=True)
                return
            if raw_type == "authorizationStateWaitOtherDeviceConfirmation":
                transition_deadline = float("inf")
                link = raw_state.get("link")
                if not isinstance(link, str) or not link.startswith("tg://"):
                    raise TelegramOperationError("TDLib returned an invalid QR authentication payload")
                if link != last_link:
                    print(
                        "Scan this one-time QR code in the official Telegram mobile app. "
                        "The underlying login token is not printed or logged.",
                        flush=True,
                    )
                    _render_terminal_qr(link)
                    last_link = link
                time.sleep(1)
                continue
            if raw_type == "authorizationStateWaitPassword":
                password = getpass.getpass("Telegram 2FA password (input hidden): ")
                try:
                    self._require_client().send_password(password)
                except RuntimeError as exc:
                    error_type = _safe_auth_error_type(exc)
                    logger.info(
                        "authorization_password_rejected account=%s error_type=%s",
                        self.account,
                        error_type,
                    )
                    print(f"Telegram rejected the 2FA password ({error_type}). Try again.", flush=True)
                finally:
                    del password
                continue
            if raw_type in {
                "authorizationStateWaitPhoneNumber",
                "authorizationStateWaitCode",
                "authorizationStateWaitEmailAddress",
                "authorizationStateWaitEmailCode",
            }:
                if time.monotonic() >= transition_deadline:
                    raise TelegramOperationError("Telegram did not enter QR confirmation state in time")
                time.sleep(0.25)
                continue
            raise NotAuthorizedError(f"Unsupported QR authorization state: {state_label}")

    def _get_raw_authorization_state(self) -> dict[str, Any]:
        client = self._require_client()
        result = client.get_authorization_state()
        try:
            result.wait(timeout=self.config.request_timeout, raise_exc=False)
        except TimeoutError as exc:
            raise TelegramOperationError("Reading Telegram authorization state timed out") from exc
        if result.error:
            error_type = _tdlib_error_type(result.error_info)
            raise TelegramOperationError(f"Telegram could not report authorization state (type={error_type})")
        if not isinstance(result.update, dict):
            raise TelegramOperationError("Telegram returned no authorization state")
        return result.update

    def _get_code_delivery_info(self) -> CodeDeliveryInfo:
        """Read and sanitize authorizationStateWaitCode metadata from TDLib."""
        raw_state = self._get_raw_authorization_state()
        if raw_state.get("@type") != "authorizationStateWaitCode":
            raise TelegramOperationError("Telegram authorization state changed before code entry; rerun auth")
        return _sanitize_code_delivery_info(raw_state.get("code_info"))

    def _resend_authentication_code(self) -> None:
        """Use TDLib's guarded resend operation; it enforces server timeout/type rules."""
        client = self._require_client()
        logger.info("authorization_code_resend_requested account=%s", self.account)
        result = client.call_method(
            "resendAuthenticationCode",
            params={"reason": {"@type": "resendCodeReasonUserRequest"}},
        )
        try:
            result.wait(timeout=self.config.request_timeout, raise_exc=False)
        except TimeoutError as exc:
            raise TelegramOperationError("Telegram code resend timed out") from exc
        if result.error:
            error_type = _tdlib_error_type(result.error_info)
            raise TelegramOperationError(
                "Telegram could not resend the code yet "
                f"(type={error_type}); keep using the existing code or wait for Telegram's resend timeout"
            )
        if not result.ok_received:
            raise TelegramOperationError("Telegram returned no confirmation for the code resend request")

    def close(self) -> None:
        client, self._client = self._client, None
        self._connection_ready.clear()
        if client is not None:
            try:
                client.stop()
            except Exception as exc:  # best effort during shutdown
                logger.warning("account_stop_failed account=%s error_type=%s", self.account, type(exc).__name__)
            else:
                logger.info("account_stopped account=%s", self.account)

    def __enter__(self) -> TdlibAdapter:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _require_client(self) -> Any:
        if self._client is None:
            raise RuntimeError("Adapter is not started")
        return self._client

    def _await(self, result: Any, operation: str) -> dict[str, Any]:
        try:
            result.wait(timeout=self.config.request_timeout, raise_exc=False)
        except TimeoutError as exc:
            raise TelegramOperationError(f"Telegram operation timed out: {operation}") from exc
        if result.error:
            info = result.error_info or {}
            code = info.get("code", "unknown")
            code = code if type(code) is int else "unknown"
            error_type = _tdlib_error_type(info)
            if code == 429:
                wait = re.search(r"(?:FLOOD_WAIT_|retry after )(\d{1,9})\b", str(info.get("message")), re.I)
                if wait:
                    error_type = f"FLOOD_WAIT_{wait[1]} retry_after_seconds={wait[1]}"
            raise TelegramOperationError(f"Telegram operation failed: {operation} code={code} type={error_type}")
        if result.update is None:
            if getattr(result, "ok_received", False):
                return {"@type": "ok"}
            raise TelegramOperationError(f"Telegram operation returned no data: {operation}")
        return result.update

    def _call(self, operation: str, result_factory: Any) -> dict[str, Any]:
        with self._call_lock:
            started = time.monotonic()
            logger.info("telegram_call account=%s operation=%s", self.account, operation)
            try:
                update = self._await(result_factory(), operation)
            except Exception as exc:
                logger.info(
                    "telegram_call_completed account=%s operation=%s status=error error_type=%s duration_ms=%d",
                    self.account,
                    operation,
                    type(exc).__name__,
                    round((time.monotonic() - started) * 1000),
                )
                raise
            logger.info(
                "telegram_call_completed account=%s operation=%s status=ok duration_ms=%d",
                self.account,
                operation,
                round((time.monotonic() - started) * 1000),
            )
            return update

    def get_me(self) -> AccountIdentity:
        raw = self._call("get_me", lambda: self._require_client().get_me())
        return AccountIdentity(
            account=self.account,
            user_id=str(raw["id"]),
            first_name=raw.get("first_name", ""),
            last_name=raw.get("last_name") or None,
            username=_username(raw),
            is_premium=bool(raw.get("is_premium", False)),
        )

    def get_saved_messages(self) -> Chat:
        """Resolve the current account's self-chat without guessing its ID or title."""
        identity = self.get_me()
        user_id = _parse_id(identity.user_id, "current_user_id")
        raw = self._call(
            "get_saved_messages",
            lambda: self._require_client().call_method(
                "createPrivateChat",
                params={"user_id": user_id, "force": False},
            ),
        )
        chat_type = raw.get("type") or {}
        if chat_type.get("@type") != "chatTypePrivate" or chat_type.get("user_id") != user_id:
            raise TelegramOperationError("TDLib returned a chat that does not match the current account's self-chat")
        return self._normalize_chat(raw)

    def list_chats(self, *, limit: int = 20, cursor: str | None = None) -> ChatPage:
        _validate_limit(limit)
        offset = _parse_nonnegative_cursor(cursor)
        if offset + limit > 100:
            raise ValueError("list_chats supports only the first 100 chats")
        raw = self._call(
            "list_chats",
            lambda: self._require_client().get_chats(limit=offset + limit),
        )
        ids = raw.get("chat_ids", [])[offset : offset + limit]
        items = tuple(self.get_chat(str(chat_id)) for chat_id in ids)
        next_cursor = str(offset + len(items)) if len(items) == limit else None
        return ChatPage(items=items, next_cursor=next_cursor)

    def get_chat(self, chat_id: str) -> Chat:
        numeric_id = _parse_id(chat_id, "chat_id")
        raw = self._call("get_chat", lambda: self._require_client().get_chat(numeric_id))
        return self._normalize_chat_with_user(raw)

    def search_chats(self, query: str, *, limit: int = 10) -> tuple[Chat, ...]:
        query = query.strip()
        if not query:
            raise ValueError("chat query must not be empty")
        if limit < 1 or limit > 20:
            raise ValueError("chat search limit must be between 1 and 20")
        client = self._require_client()
        ids: list[int] = []
        for operation, method in (
            ("search_chats_local", "searchChats"),
            ("search_chats_server", "searchChatsOnServer"),
        ):
            raw = self._call(
                operation,
                lambda method=method: client.call_method(method, params={"query": query, "limit": limit}),
            )
            for chat_id in raw.get("chat_ids", []):
                if chat_id not in ids:
                    ids.append(chat_id)
                if len(ids) >= limit:
                    break
        return tuple(self.get_chat(str(chat_id)) for chat_id in ids[:limit])

    def get_messages(
        self,
        chat_id: str,
        *,
        limit: int = 20,
        before_message_id: str | None = None,
    ) -> MessagePage:
        _validate_limit(limit)
        numeric_chat_id = _parse_id(chat_id, "chat_id")
        from_id = _parse_id(before_message_id, "before_message_id") if before_message_id else 0
        request_limit = min(limit + 1, 100) if from_id else limit
        raw = self._call(
            "get_messages",
            lambda: self._require_client().get_chat_history(
                chat_id=numeric_chat_id,
                limit=request_limit,
                from_message_id=from_id,
                offset=0,
                only_local=False,
            ),
        )
        raw_items = list(raw.get("messages", []))
        logger.info("telegram_history_result account=%s result_count=%d", self.account, len(raw_items))
        if from_id and raw_items and raw_items[0].get("id") == from_id:
            raw_items = raw_items[1:]
        items = tuple(self._normalize_message(item) for item in raw_items[:limit])
        # TDLib may return fewer than requested before the end of history. A
        # non-empty page therefore always exposes a cursor; an empty follow-up
        # page is the reliable end-of-history signal.
        next_cursor = items[-1].message_id if items else None
        return MessagePage(items=items, next_cursor=next_cursor)

    def search_messages(
        self,
        query: str,
        *,
        chat_id: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> MessagePage:
        _validate_limit(limit)
        if not query.strip():
            raise ValueError("query must not be empty")
        client = self._require_client()
        if chat_id is None:
            params = {
                "chat_list": None,
                "query": query,
                "offset": cursor or "",
                "limit": limit,
                "filter": None,
                "chat_type_filter": None,
                "min_date": 0,
                "max_date": 0,
            }
            raw = self._call("search_messages_global", lambda: client.call_method("searchMessages", params=params))
            next_cursor = raw.get("next_offset") or None
        else:
            params = {
                "chat_id": _parse_id(chat_id, "chat_id"),
                "topic_id": None,
                "query": query,
                "sender_id": None,
                "from_message_id": _parse_id(cursor, "cursor") if cursor else 0,
                "offset": 0,
                "limit": limit,
                "filter": None,
            }
            raw = self._call(
                "search_messages_chat",
                lambda: client.call_method("searchChatMessages", params=params),
            )
            raw_next = raw.get("next_from_message_id", 0)
            next_cursor = str(raw_next) if raw_next else None
        items = tuple(self._normalize_message(item) for item in raw.get("messages", []))
        return MessagePage(items=items, next_cursor=next_cursor)

    def find_voice_messages(self, *, limit: int = 10, cursor: str | None = None,
                            chat_id: str | None = None, date_from: int | None = None,
                            date_to: int | None = None, incoming_only: bool = False) -> dict[str, Any]:
        from .voice_search import find_voice_messages

        return find_voice_messages(self, limit=limit, cursor=cursor, chat_id=chat_id,
                                   date_from=date_from, date_to=date_to, incoming_only=incoming_only)

    def recent_private_incoming(
        self,
        *,
        limit: int = 5,
    ) -> RecentPrivateIncomingPage:
        _validate_limit(limit)
        client = self._require_client()
        current_user_id = _parse_id(self.get_me().user_id, "current_user_id")
        chat_ids: list[int] = []
        complete = True
        for label, chat_list in (
            ("main", None),
            ("archive", {"@type": "chatListArchive"}),
        ):
            raw = self._call(
                f"list_{label}_chats_for_incoming",
                lambda chat_list=chat_list: client.get_chats(
                    limit=_RECENT_PRIVATE_CHAT_SCAN_LIMIT,
                    chat_list=chat_list,
                ),
            )
            ids = list(raw.get("chat_ids", []))
            total_count = raw.get("total_count")
            if not isinstance(total_count, int) or total_count > len(ids):
                complete = False
            for chat_id in ids:
                if chat_id not in chat_ids:
                    chat_ids.append(chat_id)

        candidates: list[tuple[int, int, dict[str, Any]]] = []
        for chat_id in chat_ids:
            raw_chat = self._call("get_chat_for_incoming", lambda chat_id=chat_id: client.get_chat(chat_id))
            chat_type = raw_chat.get("type") or {}
            if chat_type.get("@type") != "chatTypePrivate":
                continue
            user_id = chat_type.get("user_id")
            if not isinstance(user_id, int) or user_id == current_user_id:
                continue
            last_message = raw_chat.get("last_message") or {}
            last_message_date = last_message.get("date", 0)
            if not isinstance(last_message_date, int):
                last_message_date = 0
            candidates.append((last_message_date, user_id, raw_chat))

        candidates.sort(key=lambda item: (item[0], item[2].get("id", 0)), reverse=True)

        results: list[tuple[int, RecentPrivateIncoming]] = []
        scanned_chats = 0
        for last_message_date, user_id, raw_chat in candidates:
            if len(results) >= limit:
                cutoff = sorted((date for date, _ in results), reverse=True)[limit - 1]
                if cutoff >= last_message_date:
                    break
            raw_user = self._get_user(user_id)
            if _exclude_private_user(raw_user):
                continue
            scanned_chats += 1
            incoming, history_complete = self._find_last_incoming(
                raw_chat["id"],
                raw_chat.get("last_message"),
                user_id,
                _RECENT_PRIVATE_MESSAGE_SCAN_LIMIT,
            )
            if not history_complete:
                complete = False
            if incoming is None:
                continue
            chat = self._normalize_chat(raw_chat, private_user=raw_user)
            incoming_date = incoming.get("date", 0)
            if not isinstance(incoming_date, int):
                incoming_date = 0
            results.append(
                (
                    incoming_date,
                    RecentPrivateIncoming(
                        account=self.account,
                        chat_id=chat.chat_id,
                        user_id=str(user_id),
                        title=chat.title,
                        username=chat.username,
                        unread_count=chat.unread_count,
                        last_incoming_message_id=str(incoming["id"]),
                        last_incoming_date=_iso_timestamp(incoming_date),
                    ),
                )
            )

        results.sort(key=lambda item: (item[0], item[1].chat_id), reverse=True)
        return RecentPrivateIncomingPage(tuple(item for _, item in results[:limit]), complete, scanned_chats)

    def _find_last_incoming(
        self,
        chat_id: int,
        last_message: dict[str, Any] | None,
        user_id: int,
        message_scan_limit: int,
    ) -> tuple[dict[str, Any] | None, bool]:
        if _is_incoming_from_user(last_message, user_id):
            return last_message, True
        client = self._require_client()
        cursor = 0
        seen: set[int] = set()
        scanned = 0
        for _ in range(5):
            remaining = message_scan_limit - scanned
            if remaining <= 0:
                return None, False
            raw = self._call(
                "get_history_for_incoming",
                lambda cursor=cursor, remaining=remaining: client.get_chat_history(
                    chat_id=chat_id,
                    limit=min(remaining, 100),
                    from_message_id=cursor,
                    offset=0,
                    only_local=False,
                ),
            )
            messages = list(raw.get("messages", []))
            new_messages = [message for message in messages if message.get("id") not in seen]
            if not new_messages:
                return None, not messages
            for message in new_messages:
                message_id = message.get("id")
                if isinstance(message_id, int):
                    seen.add(message_id)
                scanned += 1
                if _is_incoming_from_user(message, user_id):
                    return message, True
                if scanned >= message_scan_limit:
                    return None, False
            next_cursor = new_messages[-1].get("id")
            if not isinstance(next_cursor, int) or next_cursor == cursor:
                return None, False
            cursor = next_cursor
        return None, False

    def send_message(self, chat_id: str, text: str, *, idempotency_key: str) -> WriteResult:
        return self._write(
            operation="send_message",
            chat_id=chat_id,
            text=text,
            reply_to_message_id=None,
            idempotency_key=idempotency_key,
        )

    def reply_message(
        self,
        chat_id: str,
        reply_to_message_id: str,
        text: str,
        *,
        idempotency_key: str,
    ) -> WriteResult:
        return self._write(
            operation="reply_message",
            chat_id=chat_id,
            text=text,
            reply_to_message_id=reply_to_message_id,
            idempotency_key=idempotency_key,
        )

    def _write(
        self,
        *,
        operation: str,
        chat_id: str,
        text: str,
        reply_to_message_id: str | None,
        idempotency_key: str,
    ) -> WriteResult:
        numeric_chat_id = _parse_id(chat_id, "chat_id")
        if not text or len(text) > 4096:
            raise ValueError("text must contain 1..4096 characters")
        numeric_reply_id = _parse_id(reply_to_message_id, "reply_to_message_id") if reply_to_message_id else None
        payload = {
            "chat_id": str(numeric_chat_id),
            "text": text,
            "reply_to_message_id": str(numeric_reply_id) if numeric_reply_id else None,
        }
        reservation = self._idempotency.reserve(
            self.account,
            operation,
            idempotency_key,
            payload_digest(payload),
        )
        if not reservation.is_new:
            stored = dict(reservation.stored_result or {})
            stored["text"] = text
            return WriteResult(message=Message.from_dict(stored), replayed=True)

        reply_to = None
        if numeric_reply_id is not None:
            reply_to = {
                "@type": "inputMessageReplyToMessage",
                "message_id": numeric_reply_id,
                "quote": None,
                "checklist_task_id": 0,
            }
        sending_id = int(payload_digest({"key": idempotency_key})[:7], 16) or 1
        options = {"@type": "messageSendOptions", "sending_id": sending_id}
        params = {
            "chat_id": numeric_chat_id,
            "topic_id": None,
            "reply_to": reply_to,
            "options": options,
            "reply_markup": None,
            "input_message_content": {
                "@type": "inputMessageText",
                "text": {"@type": "formattedText", "text": text, "entities": []},
                "link_preview_options": None,
                "clear_draft": False,
            },
        }
        try:
            raw = self._send_message_and_wait(operation, params)
            message = self._normalize_message(raw)
            self._idempotency.succeed(self.account, operation, idempotency_key, message.to_dict(include_text=False))
            logger.info("telegram_write_succeeded account=%s operation=%s", self.account, operation)
            return WriteResult(message=message, replayed=False)
        except Exception:
            self._idempotency.mark_ambiguous(self.account, operation, idempotency_key)
            logger.warning("telegram_write_ambiguous account=%s operation=%s", self.account, operation)
            raise

    def _send_message_and_wait(self, operation: str, params: dict[str, Any], *, evidence: Any = None) -> dict[str, Any]:
        """Wait until TDLib replaces a pending local message with its final message."""
        client = self._require_client()
        events: queue.Queue[dict[str, Any]] = queue.Queue()

        def confirmed(message: dict[str, Any]) -> dict[str, Any]:
            expected = "messageDocument" if operation == "send_document" else "messageText"
            mid = message.get("id")
            if (type(mid) is not int or mid <= 0 or message.get("sending_state") is not None
                    or message.get("chat_id") != params["chat_id"] or message.get("is_outgoing") is not True
                    or (message.get("content") or {}).get("@type") != expected):
                raise TelegramOperationError(f"Telegram write not confirmed: {operation}")
            if evidence is not None:
                evidence(str(mid))
            return message

        def collect(update: dict[str, Any]) -> None:
            events.put(update)

        client.add_update_handler("updateMessageSendSucceeded", collect)
        client.add_update_handler("updateMessageSendFailed", collect)
        try:
            raw = self._call(operation, lambda: client.call_method("sendMessage", params=params))
            if (raw.get("sending_state") or {}).get("@type") != "messageSendingStatePending":
                return confirmed(raw)
            if evidence is not None:
                evidence(str(raw["id"]))

            local_message_id = raw.get("id")
            deadline = time.monotonic() + self.config.request_timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TelegramOperationError(f"Telegram write finalization timed out: {operation}")
                try:
                    update = events.get(timeout=remaining)
                except queue.Empty as exc:
                    raise TelegramOperationError(f"Telegram write finalization timed out: {operation}") from exc
                if update.get("old_message_id") != local_message_id:
                    continue
                updated_message = update.get("message") or {}
                if updated_message.get("chat_id") != params["chat_id"]:
                    continue
                if update.get("@type") == "updateMessageSendSucceeded" and isinstance(update.get("message"), dict):
                    return confirmed(updated_message)
                raise TelegramOperationError(f"Telegram reported that the write failed: {operation}")
        finally:
            client.remove_update_handler("updateMessageSendSucceeded", collect)
            client.remove_update_handler("updateMessageSendFailed", collect)

    def _get_user(self, user_id: int) -> dict[str, Any]:
        return self._call("get_user", lambda: self._require_client().get_user(user_id))

    def _normalize_chat_with_user(self, raw: dict[str, Any]) -> Chat:
        chat_type = raw.get("type") or {}
        private_user = None
        if chat_type.get("@type") == "chatTypePrivate" and isinstance(chat_type.get("user_id"), int):
            private_user = self._get_user(chat_type["user_id"])
        return self._normalize_chat(raw, private_user=private_user)

    def _normalize_chat(self, raw: dict[str, Any], *, private_user: dict[str, Any] | None = None) -> Chat:
        last = raw.get("last_message")
        private_title = _user_display_name(private_user) if private_user else None
        return Chat(
            account=self.account,
            chat_id=str(raw["id"]),
            kind=_chat_kind(raw.get("type", {}).get("@type")),
            title=private_title or raw.get("title", ""),
            username=_username(private_user) if private_user else _username(raw),
            unread_count=int(raw.get("unread_count", 0)),
            last_message_id=str(last["id"]) if last else None,
            last_message_date=_iso_timestamp(last.get("date", 0)) if last else None,
        )

    def _normalize_message(self, raw: dict[str, Any]) -> Message:
        return Message(
            account=self.account,
            chat_id=str(raw["chat_id"]),
            message_id=str(raw["id"]),
            sender_id=_sender_id(raw),
            date=_iso_timestamp(raw.get("date", 0)),
            text=_message_text(raw),
            content_type=raw.get("content", {}).get("@type", "unknown"),
            is_outgoing=bool(raw.get("is_outgoing", False)),
            reply_to_message_id=_reply_to_id(raw),
            attachments=tuple(item[0] for item in self._attachments(raw)),
            duration_seconds=(raw.get("content", {}).get("voice_note", {}).get("duration")
                              if raw.get("content", {}).get("@type") == "messageVoiceNote" else None),
        )

    def _attachments(self, raw: dict[str, Any]) -> list[tuple[Attachment, int]]:
        content = raw.get("content") or {}
        kind = content.get("@type")
        media = {"messageDocument": ("document", ".bin", "application/octet-stream"),
                 "messageVideo": ("video", ".mp4", "video/mp4"),
                 "messageAnimation": ("animation", ".mp4", "video/mp4"),
                 "messageAudio": ("audio", ".mp3", "audio/mpeg"),
                 "messageVoiceNote": ("voice_note", ".ogg", "audio/ogg"),
                 "messageVideoNote": ("video_note", ".mp4", "video/mp4"),
                 "messageSticker": ("sticker", ".webp", "image/webp")}
        if kind in media:
            field, extension, mime = media[kind]
            document = content.get(field) or {}
            if kind == "messageSticker":
                extension, mime = {"stickerFormatTgs": (".tgs", "application/x-tgsticker"),
                                   "stickerFormatWebm": (".webm", "video/webm")}.get(
                                       (document.get("format") or {}).get("@type"), (extension, mime))
            file = document.get("voice" if kind == "messageVoiceNote" else field) or {}
            name = document.get("file_name") or f"{field}-{raw['id']}{extension}"
            mime = document.get("mime_type") or mime
        elif kind == "messagePhoto":
            sizes = (content.get("photo") or {}).get("sizes") or []
            if not sizes:
                return []
            size = max(sizes, key=lambda item: (item.get("photo") or {}).get("size", 0))
            file = size.get("photo") or {}
            name, mime = f"photo-{raw['id']}.jpg", "image/jpeg"
        else:
            return []
        if not isinstance(file.get("id"), int) or file["id"] <= 0:
            return []
        # The account/chat/message binding is revalidated against getMessage
        # before using the private TDLib file id. Public IDs cannot select paths.
        remote = file.get("remote") or {}
        binding = {"account": self.account, "chat": str(raw["chat_id"]),
                   "message": str(raw["id"]), "kind": kind,
                   "remote_unique_id": remote.get("unique_id") or "",
                   "file_name": name, "mime_type": mime}
        item = Attachment(payload_digest(binding), self.account, str(raw["chat_id"]), str(raw["id"]),
                          name, mime, int(file.get("size") or file.get("expected_size") or 0))
        return [(item, file["id"])]

    def download_attachment(self, chat_id: str, message_id: str, attachment_id: str,
                            *, staged_reader: Any = None) -> tuple[VerifiedFile, bytes]:
        try:
            raw = self._call("get_attachment_message", lambda: self._require_client().call_method("getMessage", params={
                "chat_id": _parse_id(chat_id, "chat_id"), "message_id": _parse_id(message_id, "message_id")}))
            if str(raw.get("chat_id")) != chat_id or str(raw.get("id")) != message_id:
                raise FileError("attachment_binding_mismatch")
            selected = next((item for item in self._attachments(raw) if item[0].attachment_id == attachment_id), None)
            if selected is None:
                raise FileError("attachment_not_found")
            attachment, file_id = selected
            if attachment.size_bytes > MAX_BYTES:
                raise FileError("file_size_limit")
            for previous in self._idempotency.pending_download_details(self.account):
                previous_file_id = previous["file_id"]
                if previous["chat_id"] is not None:
                    previous_raw = self._call("recover_download_message", lambda: self._require_client().call_method(
                        "getMessage", params={"chat_id": int(previous["chat_id"]), "message_id": int(previous["message_id"])}))
                    previous_attachment = next((pair for pair in self._attachments(previous_raw)
                        if pair[0].attachment_id == previous["attachment_id"]), None)
                    if previous_attachment is None:
                        raise FileError("attachment_cleanup_required")
                    previous_file_id = previous_attachment[1]
                elif previous_file_id != file_id:
                    # A legacy session-local ID cannot authorize deleting any
                    # existing file. Only an explicit TDLib 404 proves there is
                    # no current object to reclaim. Retire both ledger versions.
                    legacy_result = None
                    def inspect_legacy() -> Any:
                        nonlocal legacy_result
                        legacy_result = self._require_client().call_method(
                            "getFile", params={"file_id": previous_file_id})
                        return legacy_result
                    try:
                        self._call("inspect_legacy_download", inspect_legacy)
                    except TelegramOperationError:
                        if (legacy_result is not None and getattr(legacy_result, "error", False)
                                and (legacy_result.error_info or {}).get("code") == 404):
                            self._idempotency.track_download(self.account, previous["file_id"], complete=True)
                            continue
                        raise FileError("attachment_cleanup_required") from None
                    raise FileError("attachment_cleanup_required")
                self._cleanup_attachment(previous_file_id, ledger_file_id=previous["file_id"])
            self._idempotency.track_download(self.account, file_id, chat_id=chat_id,
                                            message_id=message_id, attachment_id=attachment_id)
            try:
                file = self._call("download_attachment", lambda: self._require_client().call_method("downloadFile", params={
                    "file_id": file_id, "priority": 16, "offset": 0, "limit": MAX_BYTES + 1, "synchronous": True}))
                local = file.get("local") or {}
                if file.get("id") != file_id or not local.get("is_downloading_completed"):
                    raise FileError("attachment_download_incomplete")
                path = Path(local.get("path", ""))
                if path.is_relative_to(self.config.tdlib_dir):
                    data = read_trusted_file(self.config.tdlib_dir, path)
                elif staged_reader is not None:
                    data = staged_reader(path)
                else:
                    raise FileError("file_path_rejected")
                if attachment.size_bytes and len(data) != attachment.size_bytes:
                    raise FileError("attachment_size_mismatch")
                return verify_file(data, attachment.file_name, attachment.mime_type), data
            finally:
                self._cleanup_attachment(file_id)
        except FileError:
            raise
        except Exception:
            raise FileError("attachment_download_failed") from None

    def _cleanup_attachment(self, file_id: int, *, ledger_file_id: int | None = None) -> None:
        # Persisted IDs belong to downloads selected through a verified message,
        # never caller-chosen TDLib IDs. Failed cleanup blocks further downloads.
        failed = False
        for method in ("cancelDownloadFile", "deleteFile"):
            try:
                self._call("attachment_cleanup", lambda method=method: self._require_client().call_method(
                    method, params={"file_id": file_id, "only_if_pending": False} if method == "cancelDownloadFile"
                    else {"file_id": file_id}))
            except Exception:
                failed = True
        if failed:
            logger.warning("attachment_cleanup_failed account=%s", self.account)
            raise FileError("attachment_cleanup_required")
        self._idempotency.track_download(self.account, ledger_file_id if ledger_file_id is not None else file_id, complete=True)

    def send_document(self, chat_id: str, path: Path, info: VerifiedFile, *, caption: str = "",
                      idempotency_key: str, staged_reader: Any = None) -> WriteResult:
        numeric_chat = _parse_id(chat_id, "chat_id")
        if len(caption.encode("utf-16-le")) // 2 > 1024:
            raise FileError("document_caption_limit")
        digest = payload_digest({"chat_id": str(numeric_chat), **info.to_dict(), "caption": caption,
                                 "disable_content_type_detection": True, "disable_notification": False,
                                 "protect_content": False, "reply_to": None})
        try:
            reservation = self._idempotency.reserve(self.account, "send_document", idempotency_key, digest)
        except AmbiguousWriteError:
            return self._reconcile_document(chat_id, info, caption, idempotency_key, staged_reader=staged_reader)
        if not reservation.is_new:
            stored = dict(reservation.stored_result or {})
            stored["text"] = caption
            return WriteResult(Message.from_dict(stored), True)
        params = {"chat_id": numeric_chat, "topic_id": None, "reply_to": None, "reply_markup": None,
                  "options": {"@type": "messageSendOptions", "sending_id": int(digest[:7], 16) or 1,
                              "disable_notification": False, "protect_content": False},
                  "input_message_content": {"@type": "inputMessageDocument",
                      # TDLib 1.8.66 uses inputDocument, rather than the older
                      # flat inputMessageDocument schema in the HTML reference.
                      "document": {"@type": "inputDocument",
                                   "document": {"@type": "inputFileLocal", "path": str(path)},
                                   "thumbnail": None, "disable_content_type_detection": True},
                      "caption": {"@type": "formattedText", "text": caption, "entities": []}}}
        try:
            raw = self._send_message_and_wait("send_document", params,
                evidence=lambda mid: self._idempotency.document_evidence(self.account, idempotency_key, mid))
            if raw.get("sending_state") or str(raw.get("chat_id")) != chat_id:
                raise FileError("document_send_not_confirmed")
            message = self._normalize_message(raw)
            self._idempotency.succeed(self.account, "send_document", idempotency_key, message.to_dict(include_text=False))
            return WriteResult(message, False)
        except Exception:
            self._idempotency.mark_ambiguous(self.account, "send_document", idempotency_key)
            logger.warning("document_send_uncertain account=%s", self.account)
            raise AmbiguousWriteError("document_send_uncertain: retry only with the same key to check actual state") from None

    def _reconcile_document(self, chat_id: str, info: VerifiedFile, caption: str, key: str,
                            *, staged_reader: Any = None) -> WriteResult:
        message_id = self._idempotency.document_evidence(self.account, key)
        if message_id:
            try:
                raw = self._call("reconcile_document", lambda: self._require_client().call_method("getMessage", params={
                    "chat_id": _parse_id(chat_id, "chat_id"), "message_id": int(message_id)}))
                message = self._normalize_message(raw)
                if (not raw.get("sending_state") and message.chat_id == chat_id and message.message_id == message_id
                        and message.is_outgoing and (message.text or "") == caption and len(message.attachments) == 1):
                    received, _ = self.download_attachment(chat_id, message_id, message.attachments[0].attachment_id,
                                                           staged_reader=staged_reader)
                    if received == info:
                        self._idempotency.reconcile_document(self.account, key, message.to_dict(include_text=False))
                        return WriteResult(message, True)
            except Exception:
                pass
        raise AmbiguousWriteError("document_state_unresolved: no resend; verify the existing message in Telegram")


def _validate_limit(limit: int) -> None:
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100")


def _parse_id(value: str | None, name: str) -> int:
    try:
        parsed = int(value or "")
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer encoded as a string") from exc
    if parsed == 0:
        raise ValueError(f"{name} must not be zero")
    return parsed


def _parse_nonnegative_cursor(value: str | None) -> int:
    if value is None:
        return 0
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError("cursor must be a non-negative integer") from exc
    if parsed < 0:
        raise ValueError("cursor must be a non-negative integer")
    return parsed


def _chat_kind(td_type: str | None) -> ChatKind:
    return {
        "chatTypePrivate": ChatKind.PRIVATE,
        "chatTypeBasicGroup": ChatKind.BASIC_GROUP,
        "chatTypeSupergroup": ChatKind.SUPERGROUP,
        "chatTypeSecret": ChatKind.SECRET,
    }.get(td_type, ChatKind.UNKNOWN)


def _username(raw: dict[str, Any]) -> str | None:
    usernames = raw.get("usernames") or {}
    active = usernames.get("active_usernames") or []
    return active[0] if active else (raw.get("username") or None)


def _user_display_name(raw: dict[str, Any] | None) -> str | None:
    if not raw:
        return None
    name = " ".join(part for part in (raw.get("first_name"), raw.get("last_name")) if part).strip()
    return name or None


def _exclude_private_user(raw: dict[str, Any]) -> bool:
    user_id = raw.get("id")
    user_type = (raw.get("type") or {}).get("@type")
    return (
        user_id in _SYSTEM_USER_IDS
        or bool(raw.get("is_support"))
        or user_type != "userTypeRegular"
    )


def _is_incoming_from_user(raw: dict[str, Any] | None, user_id: int) -> bool:
    if not raw or raw.get("is_outgoing"):
        return False
    sender = raw.get("sender_id") or {}
    return sender.get("@type") == "messageSenderUser" and sender.get("user_id") == user_id


def _message_text(raw: dict[str, Any] | None) -> str | None:
    if not raw:
        return None
    content = raw.get("content") or {}
    if content.get("@type") == "messageText":
        return (content.get("text") or {}).get("text") or None
    caption = content.get("caption") or {}
    return caption.get("text") or None


def _sender_id(raw: dict[str, Any]) -> str | None:
    sender = raw.get("sender_id") or {}
    if sender.get("@type") == "messageSenderUser":
        return f"user:{sender.get('user_id')}"
    if sender.get("@type") == "messageSenderChat":
        return f"chat:{sender.get('chat_id')}"
    if raw.get("sender_user_id"):
        return f"user:{raw['sender_user_id']}"
    if raw.get("sender_chat_id"):
        return f"chat:{raw['sender_chat_id']}"
    return None


def _reply_to_id(raw: dict[str, Any]) -> str | None:
    reply = raw.get("reply_to") or {}
    if reply.get("@type") == "messageReplyToMessage" and reply.get("message_id"):
        return str(reply["message_id"])
    legacy = raw.get("reply_to_message_id")
    return str(legacy) if legacy else None


def _iso_timestamp(timestamp: int | float) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).isoformat().replace("+00:00", "Z")


def _authorization_state_label(raw_state: str | None) -> str:
    return {
        None: "not_started",
        "authorizationStateWaitTdlibParameters": "waiting_for_tdlib_parameters",
        "authorizationStateWaitEncryptionKey": "waiting_for_database_key",
        "authorizationStateWaitPhoneNumber": "waiting_for_phone_number",
        "authorizationStateWaitCode": "waiting_for_code",
        "authorizationStateWaitPassword": "waiting_for_password",
        "authorizationStateWaitEmailAddress": "waiting_for_email_address",
        "authorizationStateWaitEmailCode": "waiting_for_email_code",
        "authorizationStateWaitRegistration": "waiting_for_registration",
        "authorizationStateWaitOtherDeviceConfirmation": "waiting_for_qr_confirmation",
        "authorizationStateReady": "already_authorized",
        "authorizationStateLoggingOut": "logging_out",
        "authorizationStateClosing": "closing",
        "authorizationStateClosed": "closed",
    }.get(raw_state, "unknown")


@dataclass(frozen=True, slots=True)
class CodeDeliveryInfo:
    current_delivery: str
    expected_length: int | None
    resend_timeout: int
    next_delivery: str | None


_CODE_DELIVERY_LABELS = {
    "authenticationCodeTypeTelegramMessage": "Telegram message",
    "authenticationCodeTypeSms": "SMS",
    "authenticationCodeTypeCall": "voice call",
    "authenticationCodeTypeFlashCall": "flash call",
    "authenticationCodeTypeMissedCall": "missed call",
    "authenticationCodeTypeFragment": "Fragment",
    "authenticationCodeTypeFirebaseAndroid": "Firebase notification (Android)",
    "authenticationCodeTypeFirebaseIos": "Firebase notification (iOS)",
    "authenticationCodeTypeSmsPhrase": "SMS phrase",
    "authenticationCodeTypeSmsWord": "SMS word",
}


def _code_delivery_label(raw_type: Any) -> str | None:
    if not isinstance(raw_type, dict):
        return None
    return _CODE_DELIVERY_LABELS.get(raw_type.get("@type"), "unknown delivery method")


def _sanitize_code_delivery_info(raw_info: Any) -> CodeDeliveryInfo:
    info = raw_info if isinstance(raw_info, dict) else {}
    current = info.get("type") if isinstance(info.get("type"), dict) else {}
    raw_length = current.get("length")
    expected_length = raw_length if isinstance(raw_length, int) and raw_length > 0 else None
    raw_timeout = info.get("timeout")
    resend_timeout = max(raw_timeout, 0) if isinstance(raw_timeout, int) else 0
    return CodeDeliveryInfo(
        current_delivery=_code_delivery_label(current) or "unknown delivery method",
        expected_length=expected_length,
        resend_timeout=resend_timeout,
        next_delivery=_code_delivery_label(info.get("next_type")),
    )


def _print_code_delivery_info(info: CodeDeliveryInfo) -> None:
    print("Telegram login code delivery:", flush=True)
    print(f"  current delivery: {info.current_delivery}", flush=True)
    if info.expected_length is not None:
        print(f"  expected code length: {info.expected_length}", flush=True)
    if info.resend_timeout > 0:
        print(f"  resend timeout: {info.resend_timeout} seconds remaining", flush=True)
    else:
        print("  resend timeout: elapsed", flush=True)
    if info.next_delivery is not None:
        print(f"  next delivery: {info.next_delivery}", flush=True)
    else:
        print("  next delivery: unavailable", flush=True)
    if info.next_delivery is None:
        print("  resend: unavailable (no next delivery method offered by Telegram)", flush=True)
    elif info.resend_timeout == 0:
        print("  resend available: now", flush=True)


def _render_terminal_qr(link: str) -> None:
    """Render a QR with explicit colors; never print the embedded one-time link."""
    import qrcode

    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=3, box_size=1)
    qr.add_data(link)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    black_on_white = "\033[30;47m"
    reset = "\033[0m"
    glyphs = {
        (False, False): " ",
        (True, False): "▀",
        (False, True): "▄",
        (True, True): "█",
    }
    for row_index in range(0, len(matrix), 2):
        top = matrix[row_index]
        bottom = matrix[row_index + 1] if row_index + 1 < len(matrix) else [False] * len(top)
        line = "".join(glyphs[(bool(upper), bool(lower))] for upper, lower in zip(top, bottom, strict=True))
        print(f"{black_on_white}{line}{reset}", file=sys.stdout, flush=True)


def _tdlib_error_type(error_info: dict[str, Any] | None) -> str:
    message = str((error_info or {}).get("message", "TDLIB_ERROR"))
    # TDLib error identifiers are safe metadata; do not forward arbitrary text.
    allowed = (
        "PHONE_CODE_INVALID",
        "PHONE_CODE_EXPIRED",
        "PASSWORD_HASH_INVALID",
        "FLOOD_WAIT",
        "RESEND_CODE_UNAVAILABLE",
        "SEND_CODE_UNAVAILABLE",
    )
    return next((item for item in allowed if item in message), "TDLIB_ERROR")


def _safe_auth_error_type(exc: RuntimeError) -> str:
    return _tdlib_error_type({"message": str(exc)})

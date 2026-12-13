"""Bounded native voice search with stateless, scope-bound continuation.

No file bytes, chat history scans, raw message bodies, or server-side cursors.
"""
from __future__ import annotations

import base64
import binascii
import json
import time
from typing import Any

from .errors import TelegramOperationError

MAX_SEARCH_REQUESTS = 5
MAX_CHAT_REQUESTS = 20
SEARCH_SECONDS = 20
PAGE_SIZE = 100


def _date(value: int | None) -> int | None:
    if value is not None and (type(value) is not int or not 0 <= value <= 2147483647):
        raise ValueError("voice_date_must_be_unix_seconds_0_to_2147483647")
    return value


def _encode(scope: list[Any], offset: str, boundary: list[int] | None) -> str:
    data = json.dumps({"v": 1, "scope": scope, "offset": offset, "boundary": boundary},
                      separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _decode(cursor: str | None, scope: list[Any]) -> tuple[str, list[int] | None]:
    if cursor is None:
        return "", None
    try:
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= 8192:
            raise ValueError
        state = json.loads(base64.b64decode(cursor + "=" * (-len(cursor) % 4),
                                           altchars=b"-_", validate=True))
        if (type(state) is not dict or set(state) != {"v", "scope", "offset", "boundary"}
                or state["v"] != 1 or state["scope"] != scope):
            raise ValueError
        offset, boundary = state["offset"], state["boundary"]
        if not isinstance(offset, str) or len(offset) > 2048:
            raise ValueError
        if scope[1] is not None and offset and (not offset.isdecimal() or int(offset) <= 0):
            raise ValueError
        if boundary is not None and (type(boundary) is not list or len(boundary) != 3
                                    or any(type(n) is not int for n in boundary)):
            raise ValueError
        return offset, boundary
    except (ValueError, TypeError, KeyError, binascii.Error, UnicodeError):
        raise ValueError("voice_cursor_invalid_or_scope_mismatch") from None


def find_voice_messages(adapter: Any, *, limit: int = 10, cursor: str | None = None,
                        chat_id: str | None = None, date_from: int | None = None,
                        date_to: int | None = None, incoming_only: bool = False) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("voice_limit_must_be_1_to_100")
    if type(incoming_only) is not bool:
        raise ValueError("voice_incoming_only_must_be_boolean")
    if chat_id is not None:
        try:
            if not isinstance(chat_id, str) or int(chat_id) == 0 or str(int(chat_id)) != chat_id:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("voice_chat_id_must_be_nonzero_integer_string") from None
    date_from, date_to = _date(date_from), _date(date_to)
    if date_from is not None and date_to is not None and date_from >= date_to:
        raise ValueError("voice_date_from_must_precede_date_to")
    scope = [adapter.account, chat_id, date_from, date_to, incoming_only]
    offset, boundary = _decode(cursor, scope)
    items: list[dict[str, Any]] = []
    titles: dict[int, str] = {}
    searches = chats = 0
    deadline = time.monotonic() + SEARCH_SECONDS
    seen_offsets: set[str] = set()

    def result(complete: bool, reason: str) -> dict[str, Any]:
        return {"items": items, "complete": complete,
                "next_cursor": None if complete else _encode(scope, offset, boundary),
                "status": "ok" if reason in {"exhausted", "limit_reached"} else "partial",
                "reason": reason, "search_requests": searches, "chat_requests": chats,
                "scope": "telegram_searchable_cloud_chats" if chat_id is None else "selected_chat"}

    if date_to == 0:
        return result(True, "exhausted")

    client = adapter._require_client()
    while searches < MAX_SEARCH_REQUESTS and time.monotonic() < deadline:
        if offset in seen_offsets:
            return result(False, "pagination_stalled")
        seen_offsets.add(offset)
        params: dict[str, Any] = {"query": "", "limit": PAGE_SIZE,
                                  "filter": {"@type": "searchMessagesFilterVoiceNote"}}
        if chat_id is None:
            method = "searchMessages"
            params.update(chat_list=None, offset=offset, chat_type_filter=None,
                          # Live runtime date bounds omit known matching voice notes.
                          # Filter exact message.date locally, never claim false exhaustion.
                          min_date=0, max_date=0)
        else:
            method = "searchChatMessages"
            params.update(chat_id=int(chat_id), topic_id=None, sender_id=None,
                          from_message_id=int(offset or "0"), offset=0)
        searches += 1
        try:
            raw = adapter._call("find_voice_messages", lambda: client.call_method(method, params=params))
        except TelegramOperationError:
            return result(False, "tdlib_search_error")
        continuation_field = "next_offset" if chat_id is None else "next_from_message_id"
        if "messages" not in raw or continuation_field not in raw:
            raise TelegramOperationError("voice_search_invalid_response")
        if chat_id is not None and (type(raw[continuation_field]) is not int or raw[continuation_field] < 0):
            raise TelegramOperationError("voice_search_invalid_response")
        messages = raw["messages"]
        next_offset = (raw.get("next_offset") or "") if chat_id is None else str(raw.get("next_from_message_id") or "")
        if (not isinstance(messages, list) or len(messages) > PAGE_SIZE
                or not isinstance(next_offset, str) or len(next_offset) > 2048):
            raise TelegramOperationError("voice_search_invalid_response")
        if any(not isinstance(m, dict) or any(type(m.get(field)) is not int for field in ("date", "chat_id", "id"))
               for m in messages):
            raise TelegramOperationError("voice_search_invalid_message_metadata")
        # TDLib documents descending (date, chat_id, message_id) globally.
        messages = sorted(messages, key=lambda m: (int(m["date"]), int(m["chat_id"]), int(m["id"])), reverse=True)
        for message in messages:
            key = [int(message["date"]), int(message["chat_id"]), int(message["id"])]
            if boundary is not None and key >= boundary:
                continue
            if time.monotonic() >= deadline:
                return result(False, "time_budget")
            if chat_id is not None and str(message["chat_id"]) != chat_id:
                raise TelegramOperationError("voice_search_chat_binding_mismatch")
            if (message.get("content") or {}).get("@type") != "messageVoiceNote":
                return result(False, "unexpected_message_type")
            if chat_id is None and date_from is not None and key[0] < date_from:
                # Global native order guarantees all following messages are older.
                boundary = key
                return result(True, "exhausted")
            if ((date_from is not None and key[0] < date_from)
                    or (date_to is not None and key[0] >= date_to)
                    or (incoming_only and message.get("is_outgoing", False))):
                boundary = key
                continue
            normalized = adapter._normalize_message(message)
            if len(normalized.attachments) != 1:
                return result(False, "voice_attachment_unavailable")
            cid = int(message["chat_id"])
            if cid not in titles:
                if chats >= MAX_CHAT_REQUESTS:
                    return result(False, "chat_budget")
                chats += 1
                try:
                    chat = adapter._call("voice_chat_metadata", lambda: client.call_method("getChat", params={"chat_id": cid}))
                except TelegramOperationError:
                    return result(False, "tdlib_chat_error")
                if chat.get("id") != cid or not isinstance(chat.get("title"), str):
                    return result(False, "chat_metadata_unavailable")
                titles[cid] = chat["title"]
            attachment = normalized.attachments[0]
            item = {**attachment.to_dict(), "chat_title": titles[cid], "sender_id": normalized.sender_id,
                    "date": normalized.date, "is_outgoing": normalized.is_outgoing,
                    "content_type": normalized.content_type}
            duration = message["content"].get("voice_note", {}).get("duration")
            if type(duration) is int and duration >= 0:
                item["duration_seconds"] = duration
            items.append(item)
            boundary = key
            if len(items) == limit:
                # Resume the same native page and skip the consumed prefix. No
                # overfetched matching messages are lost; limit may change later.
                return result(False, "limit_reached")
        if not next_offset:
            return result(True, "exhausted")
        if next_offset == offset or next_offset in seen_offsets:
            return result(False, "pagination_stalled")
        offset = next_offset
    return result(False, "search_budget" if searches >= MAX_SEARCH_REQUESTS else "time_budget")

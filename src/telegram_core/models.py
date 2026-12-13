"""Transport-independent normalized Telegram models."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class ChatKind(StrEnum):
    PRIVATE = "private"
    BASIC_GROUP = "basic_group"
    SUPERGROUP = "supergroup"
    SECRET = "secret"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    account: str
    user_id: str
    first_name: str
    last_name: str | None
    username: str | None
    is_premium: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Chat:
    account: str
    chat_id: str
    kind: ChatKind
    title: str
    username: str | None
    unread_count: int
    last_message_id: str | None
    last_message_date: str | None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["kind"] = self.kind.value
        return data


@dataclass(frozen=True, slots=True)
class Message:
    account: str
    chat_id: str
    message_id: str
    sender_id: str | None
    date: str
    text: str | None
    content_type: str
    is_outgoing: bool
    reply_to_message_id: str | None
    attachments: tuple[Attachment, ...] = ()
    duration_seconds: int | None = None

    def to_dict(self, *, include_text: bool = True) -> dict[str, Any]:
        data = asdict(self)
        data["attachments"] = [attachment.to_dict() for attachment in self.attachments]
        if self.duration_seconds is None:
            data.pop("duration_seconds")
        if not include_text:
            data["text"] = None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Message:
        values = dict(data)
        values["attachments"] = tuple(Attachment(**item) for item in values.get("attachments", ()))
        return cls(**values)


@dataclass(frozen=True, slots=True)
class Attachment:
    attachment_id: str
    account: str
    chat_id: str
    message_id: str
    file_name: str
    mime_type: str
    size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ChatPage:
    items: tuple[Chat, ...]
    next_cursor: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "next_cursor": self.next_cursor,
        }


@dataclass(frozen=True, slots=True)
class MessagePage:
    items: tuple[Message, ...]
    next_cursor: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "next_cursor": self.next_cursor,
        }


@dataclass(frozen=True, slots=True)
class RecentPrivateIncoming:
    account: str
    chat_id: str
    user_id: str
    title: str
    username: str | None
    unread_count: int
    last_incoming_message_id: str
    last_incoming_date: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class RecentPrivateIncomingPage:
    items: tuple[RecentPrivateIncoming, ...]
    complete: bool
    scanned_chats: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "complete": self.complete,
            "scanned_chats": self.scanned_chats,
        }


@dataclass(frozen=True, slots=True)
class WriteResult:
    message: Message
    replayed: bool

    def to_dict(self) -> dict[str, Any]:
        return {"message": self.message.to_dict(), "replayed": self.replayed}

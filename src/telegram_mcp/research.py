"""Synthetic data only. No account, session, provider, URL or filesystem inputs."""
from typing import Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from telegram_core.models import AccountIdentity, Chat, ChatKind, ChatPage, Message, MessagePage

mcp = MCPServer("Unofficial Telegram MCP Research",
                instructions="Offline generated examples only. No real chats, channels or actions.")
read = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
Slot = Literal["personal", "test"]


def example(account: Slot) -> Chat:
    return Chat(account, "42", ChatKind.PRIVATE, "Synthetic example", None, 0, "1",
                "2026-01-01T00:00:00Z")


@mcp.tool(annotations=read)
def telegram_get_me(account: Slot = "personal") -> dict:
    """Return a generated identity."""
    return AccountIdentity(account, "1" if account == "personal" else "2",
                           "Synthetic", None, None, False).to_dict()


@mcp.tool(annotations=read)
def telegram_list_chats(account: Slot = "personal") -> dict:
    """List the single example conversation."""
    return ChatPage((example(account),), None).to_dict()


@mcp.tool(annotations=read)
def telegram_get_chat(chat_id: Literal["42"], account: Slot = "personal") -> dict:
    """Return the sample private chat only."""
    return example(account).to_dict()


@mcp.tool(annotations=read)
def telegram_get_messages(chat_id: Literal["42"], account: Slot = "personal") -> dict:
    """Read one synthetic message. No provider is called."""
    msg = Message(account, chat_id, "1", "3", "2026-01-01T00:00:00Z",
                  "Synthetic message for " + account, "text", False, None)
    return MessagePage((msg,), None).to_dict()

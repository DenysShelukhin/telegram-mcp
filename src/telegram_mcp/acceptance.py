"""Live local MCP acceptance client; no LLM or remote transport is involved."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.client import Transport
from mcp.types import CallToolResult, TextContent

from telegram_core.accounts import AccountManager
from telegram_core.errors import TelegramCoreError
from telegram_mcp.file_tools import FILE_TOOLS

EXPECTED_TOOLS = {
    "telegram_get_me",
    "telegram_list_chats",
    "telegram_get_chat",
    "telegram_get_messages",
    "telegram_search_messages",
    "telegram_recent_private_incoming",
    "telegram_find_voice_messages",
    "telegram_transcribe_voice",
    "telegram_send_message",
    "telegram_reply_message",
}

MCP_ENVIRONMENT_KEYS = (
    "TELEGRAM_MCP_ENABLE_LIVE",
    "TELEGRAM_MCP_ALLOW_WRITES",
    "TELEGRAM_MCP_FILES",
    "TELEGRAM_MCP_DEFAULT_ACCOUNT",
    "TELEGRAM_MCP_STATE_ROOT",
    "TELEGRAM_TEST_API_ID_FILE",
    "TELEGRAM_TEST_API_HASH_FILE",
    "TELEGRAM_TEST_PHONE_FILE",
    "TELEGRAM_TEST_DB_KEY_FILE",
    "TELEGRAM_PERSONAL_API_ID_FILE",
    "TELEGRAM_PERSONAL_API_HASH_FILE",
    "TELEGRAM_PERSONAL_PHONE_FILE",
    "TELEGRAM_PERSONAL_DB_KEY_FILE",
    "TELEGRAM_CORE_LOG_LEVEL",
)


class AcceptanceError(RuntimeError):
    pass


def _data(result: CallToolResult) -> dict[str, Any]:
    if result.is_error:
        detail = "tool call failed"
        if result.content and isinstance(result.content[0], TextContent):
            detail = result.content[0].text
        raise AcceptanceError(detail)
    if not isinstance(result.structured_content, dict):
        raise AcceptanceError("tool returned no structured content")
    return result.structured_content


def _resolve_saved_messages_chat_id() -> str:
    """Resolve self-chat through TDLib before starting the MCP subprocess."""
    adapter = AccountManager().adapter("test")
    try:
        adapter.start()
        return adapter.get_saved_messages().chat_id
    finally:
        adapter.close()


async def run_acceptance(
    target: StdioServerParameters | Transport,
    *,
    transport: str,
    stage_label: str,
    client_mode: str = "auto",
) -> dict[str, Any]:
    if os.environ.get("TELEGRAM_MCP_ALLOW_WRITES") != "1":
        raise AcceptanceError("Live acceptance writes to Saved Messages and requires explicit write opt-in")
    token = uuid.uuid4().hex
    key_prefix = stage_label.lower().replace(" ", "-")
    send_key = f"{key_prefix}-send-{token}"
    reply_key = f"{key_prefix}-reply-{token}"
    blocked_key = f"{key_prefix}-blocked-{token}"
    send_text = f"telegram-mcp {stage_label} acceptance {token}"
    reply_text = f"telegram-mcp {stage_label} reply {token}"
    saved_chat_id = _resolve_saved_messages_chat_id()

    async with Client(target, mode=client_mode) as client:
        protocol_version = client.protocol_version
        if not protocol_version or client.server_capabilities.tools is None:
            raise AcceptanceError("MCP initialization did not negotiate tool capabilities")
        if client_mode == "legacy" and protocol_version == "2026-07-28":
            raise AcceptanceError("legacy initialize/session handshake was not negotiated")
        listed = await client.list_tools()
        tool_names = {tool.name for tool in listed.tools}
        if tool_names not in (EXPECTED_TOOLS, EXPECTED_TOOLS | FILE_TOOLS):
            raise AcceptanceError(f"unexpected tool set: {sorted(tool_names)}")

        identity = _data(await client.call_tool("telegram_get_me", {"account": "test"}))
        if identity.get("account") != "test":
            raise AcceptanceError("explicit test-account routing returned a different account")

        chats = _data(await client.call_tool("telegram_list_chats", {"account": "test", "limit": 20}))
        chat_items = chats.get("items")
        if not isinstance(chat_items, list):
            raise AcceptanceError("list_chats returned no items list")
        forbidden_metadata_keys = {"text", "last_message_preview", "preview", "message_body"}
        if any(forbidden_metadata_keys.intersection(item) for item in chat_items if isinstance(item, dict)):
            raise AcceptanceError("list_chats exposed message content")

        chat = _data(
            await client.call_tool("telegram_get_chat", {"account": "test", "chat_id": saved_chat_id})
        )
        if str(chat.get("chat_id")) != saved_chat_id:
            raise AcceptanceError("get_chat returned a different chat")

        _data(
            await client.call_tool(
                "telegram_get_messages",
                {"account": "test", "chat_id": saved_chat_id, "limit": 5},
            )
        )

        blocked_chat_id = next(
            (
                str(item["chat_id"])
                for item in chat_items
                if isinstance(item, dict) and str(item.get("chat_id")) != saved_chat_id
            ),
            "0",
        )
        blocked = await client.call_tool(
            "telegram_send_message",
            {
                "chat_id": blocked_chat_id,
                "text": "telegram-mcp Stage 2 blocked-write probe",
                "idempotency_key": blocked_key,
                "account": "test",
            },
        )
        if not blocked.is_error:
            raise AcceptanceError("write outside Saved Messages was not rejected")

        sent = _data(
            await client.call_tool(
                "telegram_send_message",
                {
                    "chat_id": saved_chat_id,
                    "text": send_text,
                    "idempotency_key": send_key,
                    "account": "test",
                },
            )
        )
        sent_message = sent.get("message")
        if not isinstance(sent_message, dict) or sent.get("replayed") is not False:
            raise AcceptanceError("initial send returned an invalid result")
        sent_id = str(sent_message["message_id"])

        duplicate = _data(
            await client.call_tool(
                "telegram_send_message",
                {
                    "chat_id": saved_chat_id,
                    "text": send_text,
                    "idempotency_key": send_key,
                    "account": "test",
                },
            )
        )
        duplicate_message = duplicate.get("message")
        if (
            duplicate.get("replayed") is not True
            or not isinstance(duplicate_message, dict)
            or str(duplicate_message.get("message_id")) != sent_id
        ):
            raise AcceptanceError("duplicate idempotent send did not replay the original result")

        reply = _data(
            await client.call_tool(
                "telegram_reply_message",
                {
                    "chat_id": saved_chat_id,
                    "reply_to_message_id": sent_id,
                    "text": reply_text,
                    "idempotency_key": reply_key,
                    "account": "test",
                },
            )
        )
        reply_message = reply.get("message")
        if not isinstance(reply_message, dict) or str(reply_message.get("reply_to_message_id")) != sent_id:
            raise AcceptanceError("reply did not reference the sent message")
        reply_id = str(reply_message["message_id"])

        found_ids: set[str] = set()
        for _ in range(10):
            search = _data(
                await client.call_tool(
                    "telegram_search_messages",
                    {"account": "test", "query": token, "chat_id": saved_chat_id, "limit": 10},
                )
            )
            found_ids = {
                str(item.get("message_id"))
                for item in search.get("items", [])
                if isinstance(item, dict)
            }
            if {sent_id, reply_id}.issubset(found_ids):
                break
            await asyncio.sleep(1)
        else:
            raise AcceptanceError("search did not find the acceptance send and reply")

    return {
        "status": "PASS",
        "transport": transport,
        "protocol_version": protocol_version,
        "connection_negotiation": "PASS",
        "session_handshake": "PASS" if client_mode == "legacy" else "NOT_APPLICABLE",
        "account": "test",
        "tools": sorted(tool_names),
        "checks": {
            "tool_discovery": "PASS",
            "get_me": "PASS",
            "list_chats_metadata_only": "PASS",
            "get_chat": "PASS",
            "get_messages": "PASS",
            "search_messages": "PASS",
            "send_saved_messages": "PASS",
            "reply_saved_messages": "PASS",
            "blocked_non_self_write": "PASS",
            "idempotent_replay": "PASS",
        },
        "self_chat_id": saved_chat_id,
        "sent_message_id": sent_id,
        "reply_message_id": reply_id,
        "duplicate_replayed": True,
    }


def emit_acceptance(
    target: StdioServerParameters | Transport,
    *,
    transport: str,
    stage_label: str,
    client_mode: str = "auto",
) -> None:
    try:
        report = asyncio.run(
            run_acceptance(
                target,
                transport=transport,
                stage_label=stage_label,
                client_mode=client_mode,
            )
        )
    except (AcceptanceError, TelegramCoreError, ValueError, OSError) as exc:
        print(f"acceptance error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def main() -> None:
    child_env = {key: os.environ[key] for key in MCP_ENVIRONMENT_KEYS if key in os.environ}
    parameters = StdioServerParameters(command="telegram-mcp-live", env=child_env or None)
    emit_acceptance(parameters, transport="stdio", stage_label="live stdio")


if __name__ == "__main__":
    main()

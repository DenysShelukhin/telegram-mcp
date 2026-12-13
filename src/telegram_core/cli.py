"""Local-only diagnostic and authorization CLI for the Telegram core."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .accounts import AccountManager
from .config import AccountConfig, default_account
from .errors import TelegramCoreError
from .logging import configure_logging


def _emit(value: Any) -> None:
    json.dump(value, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def _add_account(parser: argparse.ArgumentParser) -> None:
    account = default_account()
    parser.add_argument("--account", default=account, help=f"configured account alias (default: {account})")


def _add_limit(parser: argparse.ArgumentParser, default: int = 20) -> None:
    parser.add_argument("--limit", type=int, default=default)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="telegram-core", description="Local TDLib Telegram core diagnostic CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="check local files and optionally the Telegram session")
    _add_account(doctor)
    doctor.add_argument("--online", action="store_true", help="also connect to TDLib and call get_me")

    auth = sub.add_parser("auth", help="authorize an account interactively in this TTY")
    _add_account(auth)
    auth_mode = auth.add_mutually_exclusive_group()
    auth_mode.add_argument(
        "--resend-code",
        action="store_true",
        help="ask TDLib to resend only when it is already waiting for a code and Telegram allows it",
    )
    auth_mode.add_argument(
        "--qr",
        action="store_true",
        help="authorize by scanning a one-time TDLib QR code in an official Telegram mobile app",
    )

    me = sub.add_parser("get-me", help="show the authorized account identity")
    _add_account(me)

    saved = sub.add_parser("saved-messages", help="resolve the current account's Saved Messages self-chat")
    _add_account(saved)

    chats = sub.add_parser("list-chats", help="list recent chats")
    _add_account(chats)
    _add_limit(chats)
    chats.add_argument("--cursor")

    chat = sub.add_parser("get-chat", help="show one chat")
    _add_account(chat)
    chat.add_argument("chat_id")

    messages = sub.add_parser("get-messages", help="show chat history without marking it read")
    _add_account(messages)
    messages.add_argument("chat_id")
    _add_limit(messages)
    messages.add_argument("--before-message-id")

    search = sub.add_parser("search-messages", help="search globally or inside one chat")
    _add_account(search)
    search.add_argument("query")
    search.add_argument("--chat-id")
    _add_limit(search)
    search.add_argument("--cursor")

    send = sub.add_parser("send-message", help="send a text message")
    _add_account(send)
    send.add_argument("chat_id")
    send.add_argument("text")
    send.add_argument("--idempotency-key", required=True)

    reply = sub.add_parser("reply-message", help="reply to a specific message")
    _add_account(reply)
    reply.add_argument("chat_id")
    reply.add_argument("reply_to_message_id")
    reply.add_argument("text")
    reply.add_argument("--idempotency-key", required=True)
    return parser


def _secret_paths(alias: str) -> dict[str, Path]:
    prefix = f"TELEGRAM_{alias.upper()}_"
    return {
        "api_id": Path(os.environ.get(prefix + "API_ID_FILE", f"/run/secrets/telegram_{alias}_api_id")),
        "api_hash": Path(os.environ.get(prefix + "API_HASH_FILE", f"/run/secrets/telegram_{alias}_api_hash")),
        "phone": Path(os.environ.get(prefix + "PHONE_FILE", f"/run/secrets/telegram_{alias}_phone")),
        "db_key": Path(os.environ.get(prefix + "DB_KEY_FILE", f"/run/secrets/telegram_{alias}_db_key")),
    }


def _doctor(alias: str, online: bool) -> dict[str, Any]:
    paths = _secret_paths(alias)
    report: dict[str, Any] = {
        "account": alias,
        "uid": os.getuid(),
        "secrets": {name: {"path": str(path), "present": path.is_file()} for name, path in paths.items()},
        "online": False,
    }
    missing = [name for name, path in paths.items() if not path.is_file()]
    if missing:
        report["status"] = "configuration_required"
        report["missing"] = missing
        return report

    config = AccountConfig.from_environment(alias)
    config.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    report["state"] = {
        "path": str(config.state_dir),
        "writable": os.access(config.state_dir, os.W_OK),
        "tdlib_database_present": (config.tdlib_dir / "database").is_dir(),
    }
    if not report["state"]["writable"]:
        report["status"] = "state_not_writable"
        return report
    if online:
        adapter = AccountManager().adapter(alias)
        try:
            adapter.start()
            identity = adapter.get_me()
            report["online"] = True
            report["user_id"] = identity.user_id
        finally:
            adapter.close()
    report["status"] = "ok"
    return report


def _run(args: argparse.Namespace) -> Any:
    if args.command == "doctor":
        return _doctor(args.account, args.online)

    if args.command in {"send-message", "reply-message"}:
        from telegram_mcp.policy import Policy, Capability
        action = Capability.SEND if args.command == "send-message" else Capability.REPLY
        Policy().require(args.account, action)
    adapter = AccountManager().adapter(args.account)
    if args.command == "auth":
        adapter.authorize_interactive(resend_code=args.resend_code, qr=args.qr)
        return {"status": "authorized", "account": args.account}

    try:
        adapter.start()
        if args.command == "get-me":
            return adapter.get_me().to_dict()
        if args.command == "saved-messages":
            return adapter.get_saved_messages().to_dict()
        if args.command == "list-chats":
            return adapter.list_chats(limit=args.limit, cursor=args.cursor).to_dict()
        if args.command == "get-chat":
            return adapter.get_chat(args.chat_id).to_dict()
        if args.command == "get-messages":
            return adapter.get_messages(
                args.chat_id,
                limit=args.limit,
                before_message_id=args.before_message_id,
            ).to_dict()
        if args.command == "search-messages":
            return adapter.search_messages(
                args.query,
                chat_id=args.chat_id,
                limit=args.limit,
                cursor=args.cursor,
            ).to_dict()
        if args.command in {"send-message", "reply-message"}:
            Policy().require_write_destination(args.account, action, args.chat_id, adapter.get_saved_messages().chat_id)
        if args.command == "send-message":
            return adapter.send_message(
                args.chat_id,
                args.text,
                idempotency_key=args.idempotency_key,
            ).to_dict()
        if args.command == "reply-message":
            return adapter.reply_message(
                args.chat_id,
                args.reply_to_message_id,
                args.text,
                idempotency_key=args.idempotency_key,
            ).to_dict()
        raise AssertionError(f"Unhandled command: {args.command}")
    finally:
        adapter.close()


def main() -> None:
    configure_logging()
    args = _build_parser().parse_args()
    try:
        _emit(_run(args))
    except (TelegramCoreError, ValueError, OSError) as exc:
        # Expected errors are deliberately rendered without repr(args), request
        # payloads, environment values, or tracebacks that could expose secrets.
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()

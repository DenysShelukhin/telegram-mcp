#!/usr/bin/env python3
"""Initialize private configuration for the research or operator profile."""
import os
from pathlib import Path
import secrets
import re
import stat
import sys

if os.getuid() == 0 or os.getgid() == 0:
    raise SystemExit("Run as a regular user")
root = Path(".local/secrets")


def private(path, flags):
    return os.open(path, flags, 0o600)


def check_owned(path, *, directory):
    info = path.lstat()
    expected = 0o700 if directory else 0o600
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected_type(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != expected:
        raise SystemExit(f"{path.name}: expected a user-owned {'directory' if directory else 'file'} with mode {expected:o}")


def directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    check_owned(path, directory=True)


def keep_private(path, contents):
    try:
        with open(path, "x", opener=private) as stream:
            stream.write(contents)
    except FileExistsError:
        pass
    check_owned(path, directory=False)


def live_setup(action, path, account):
    if account not in ("personal", "test"):
        raise SystemExit("Choose the personal or test account")
    base = Path(path)
    source = Path(__file__).resolve().parents[1]
    if (not base.is_absolute() or not re.fullmatch(r"/[a-zA-Z0-9_./-]+", path)
            or base != base.resolve() or base.is_relative_to(source) or source.is_relative_to(base)):
        raise SystemExit("Choose a canonical absolute private path outside the source tree (letters, digits, / . _ -)")
    location = base / "secrets"
    env = base / "compose.env"
    if action == "live":
        for parent in (base, base / "state", location):
            directory(parent)
        keep_private(env, f"""MCP_LOCAL_UID={os.getuid()}
MCP_LOCAL_GID={os.getgid()}
MCP_LIVE_STATE_DIR={base}/state
MCP_LIVE_SECRETS_DIR={location}
TELEGRAM_MCP_ENABLE_LIVE=0
TELEGRAM_MCP_ALLOW_WRITES=0
TELEGRAM_MCP_FILES=0
""")
        keep_private(location / f"telegram_{account}_db_key", secrets.token_hex(32))
        keep_private(location / "http_token", secrets.token_hex(32))
        print("Private directories and local keys ready. Review compose.env and complete operator provisioning.")
        return
    for parent in (base, base / "state", location):
        check_owned(parent, directory=True)
    check_owned(env, directory=False)
    for suffix in ("api_id", "api_hash", "phone", "db_key"):
        check_owned(location / f"telegram_{account}_{suffix}", directory=False)
    check_owned(location / "http_token", directory=False)
    print(f"Private file permissions verified for {account}.")


if len(sys.argv) == 4 and sys.argv[1] in ("live", "live-check"):
    try:
        live_setup(*sys.argv[1:])
    except OSError as exc:
        raise SystemExit(f"Private configuration unavailable: {exc.strerror}") from None
elif sys.argv[1:] == ["rotate"]:
    with open(root/"new_token", "x", opener=private) as f:
        f.write(secrets.token_hex(32))
    os.replace(root/"new_token", root/"http_token")
elif len(sys.argv) == 1:
    Path(".local").mkdir(mode=0o700)
    root.mkdir(mode=0o700)
    Path(".local/state").mkdir(mode=0o700)
    with open(".env","x",opener=private) as f:
        f.write(f"LOCAL_UID={os.getuid()}\nLOCAL_GID={os.getgid()}\n")
    with open(root/"http_token","x",opener=private) as f:
        f.write(secrets.token_hex(32))
else:
    raise SystemExit("Usage: scripts/init.py [rotate | live ABSOLUTE_PATH ALIAS | live-check ABSOLUTE_PATH ALIAS]")

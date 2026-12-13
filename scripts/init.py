#!/usr/bin/env python3
"""Create only an ephemeral research HTTP credential."""
import os
from pathlib import Path
import secrets
import sys

if os.getuid() == 0 or os.getgid() == 0:
    raise SystemExit("Run as a regular user")
root = Path(".local/secrets")


def private(path, flags):
    return os.open(path, flags, 0o600)


if sys.argv[1:] == ["rotate"]:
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
    raise SystemExit("Usage: scripts/init.py [rotate]")

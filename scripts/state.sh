#!/bin/sh
set -eu
umask 077
case "$1" in
backup)
  test ! -e "$2"
  docker compose down
  python3 - "$2" <<'PY'
import os,sys,tarfile
with open(sys.argv[1],"xb",opener=lambda p,f:os.open(p,f,0o600)) as output:
    with tarfile.open(fileobj=output,mode="w") as t:
        t.add(".env")
        t.add(".local")
PY
  ;;
restore)
  test ! -e .local && test ! -e .env || exit 1
  python3 - "$2" <<'PY'
import sys,tarfile
from pathlib import Path
with tarfile.open(sys.argv[1]) as t:
    for m in t:
        if not (m.isfile() or m.isdir()) or not (m.name==".env" or Path(m.name).parts[:1]==(".local",)):
            raise ValueError("Unexpected backup member")
    t.extractall(filter="data")
PY
  chmod -R go-rwx .local .env
  ;;
*) exit 2 ;;
esac

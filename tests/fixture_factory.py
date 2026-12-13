"""Render a synthetic PDF in memory; no test documents need to be committed."""
from __future__ import annotations

import json
from pathlib import Path


def synthetic_pdf() -> bytes:
    spec = json.loads(Path(__file__).with_name("synthetic_pdf_spec.json").read_text())
    data = spec["header"].encode("ascii")
    offsets = {}
    for index, body in enumerate(spec["objects"], 1):
        offsets[f"offset_{index-1}"] = f"{len(data):010d}"
        data += f"{index} 0 obj\n".encode("ascii") + body.encode("ascii") + b"\nendobj\n"
    return data + spec["trailer"].format(xref=len(data), **offsets).encode("ascii")


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 2:
        raise SystemExit("usage: python tests/fixture_factory.py OUTPUT.pdf")
    Path(sys.argv[1]).write_bytes(synthetic_pdf())

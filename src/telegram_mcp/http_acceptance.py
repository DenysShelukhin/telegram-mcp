"""Explicit live acceptance over the authenticated local HTTP launcher."""

from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
from mcp.client.streamable_http import streamable_http_client

from .acceptance import emit_acceptance


@asynccontextmanager
async def authenticated_transport():
    token = Path("/run/secrets/http_token").read_text().strip()
    async with httpx2.AsyncClient(
        headers={"Authorization": "Bearer " + token},
        trust_env=False,
    ) as http:
        async with streamable_http_client("http://127.0.0.1:8000/mcp", http_client=http) as streams:
            yield streams[:2]


def main() -> None:
    emit_acceptance(
        authenticated_transport(),
        transport="streamable-http",
        stage_label="live HTTP",
        client_mode="legacy",
    )


if __name__ == "__main__":
    main()

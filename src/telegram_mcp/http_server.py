"""Single-owner Streamable HTTP server. TLS belongs at the trusted edge."""
import hmac
import logging
import re
from pathlib import Path

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import PlainTextResponse

from telegram_core.logging import configure_logging
from .research import mcp

HTTP_TRANSPORT_SECURITY = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=["127.0.0.1:*", "localhost:*", "telegram-mcp-http:*"],
    allowed_origins=[],
)


def protected(app, token):
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("Generate a fresh HTTP token")
    expected = b"Bearer " + token.encode("ascii")

    async def gateway(scope, receive, send):
        if scope["type"] == "http":
            values = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
            if len(values) != 1 or not hmac.compare_digest(values[0], expected):
                return await PlainTextResponse("Unauthorized", 401, headers={
                    "WWW-Authenticate": "Bearer"})(scope, receive, send)
            if scope["path"] == "/ready" and scope["method"] == "GET":
                return await PlainTextResponse("ready")(scope, receive, send)
        await app(scope, receive, send)

    return gateway


def serve(server):
    configure_logging()
    for name in ("streamable_http_manager", "streamable_http"):
        logging.getLogger("mcp.server." + name).setLevel(logging.WARNING)
    token = Path("/run/secrets/http_token").read_text().strip()
    app = server.streamable_http_app(host="127.0.0.1", json_response=True,
                                  transport_security=HTTP_TRANSPORT_SECURITY)
    uvicorn.run(protected(app, token), host="127.0.0.1", port=8000, access_log=False,
                proxy_headers=False, ws="none", log_config=None)



def main():
    serve(mcp)


def live_main():
    from .server import configured_server

    serve(configured_server())


if __name__ == "__main__":
    main()

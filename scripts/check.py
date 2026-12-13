#!/usr/bin/env python3
"""Verify authentication, initialization and tool discovery without opening TDLib."""
import argparse
import http.client
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--live", action="store_true", help="check live discovery only, without calling a Telegram tool")
parser.add_argument("--token-file", type=Path, default=Path("/run/secrets/http_token"))
parser.add_argument("--container", action="store_true", help=argparse.SUPPRESS)
args = parser.parse_args()
port=8000
token=args.token_file.read_text().strip()
headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
def request(method, body, status, *, path="/mcp"):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
    conn.request(method,path,json.dumps(body) if body else None,headers)
    response=conn.getresponse()
    data=response.read()
    conn.close()
    if response.status!=status:
        raise RuntimeError((response.status,status))
    return response,json.loads(data) if data and response.getheader("Content-Type","").startswith("application/json") else {}
request("POST",{},401)
headers["Authorization"]="Bearer "+token
if args.live:
    request("GET", None, 200, path="/ready")
r,hello=request("POST",dict(jsonrpc="2.0",id=1,method="initialize",params={
    "protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"check","version":"1"}}),200)
headers["Mcp-Session-Id"]=r.headers["mcp-session-id"]
headers["MCP-Protocol-Version"]=hello["result"]["protocolVersion"]
request("POST",dict(jsonrpc="2.0",method="notifications/initialized"),202)
_,result=request("POST",dict(jsonrpc="2.0",id=2,method="tools/list"),200)
names={t["name"] for t in result["result"]["tools"]}
expected = {"telegram_get_me", "telegram_list_chats", "telegram_get_chat", "telegram_get_messages"}
if args.live:
    expected |= {"telegram_search_messages", "telegram_recent_private_incoming", "telegram_find_voice_messages",
                 "telegram_transcribe_voice", "telegram_send_message", "telegram_reply_message"}
    if not expected <= names:
        raise RuntimeError("Missing live tools")
    for header, value, status in (("Host", "wrong.invalid", 421), ("Origin", "https://wrong.invalid", 403)):
        headers[header] = value
        try:
            request("POST", dict(jsonrpc="2.0", id=3, method="tools/list"), status)
        finally:
            del headers[header]
else:
    if names != expected:
        raise RuntimeError("Unexpected tool surface")
    _, sample = request("POST", dict(jsonrpc="2.0", id=3, method="tools/call",
                       params={"name":"telegram_get_messages","arguments":{"chat_id":"42"}}), 200)
    if "Synthetic message" not in str(sample["result"]):
        raise RuntimeError("Unexpected fixture response")
request("DELETE",None,200)
print(headers["MCP-Protocol-Version"],len(names),"tools")

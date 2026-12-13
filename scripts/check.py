#!/usr/bin/env python3
"""Verify authentication, initialization and tool discovery without opening TDLib."""
import http.client, json
from pathlib import Path

port=8000
token=Path("/run/secrets/http_token").read_text().strip()
headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
def request(method, body, status):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
    conn.request(method,"/mcp",json.dumps(body) if body else None,headers)
    response=conn.getresponse()
    data=response.read()
    conn.close()
    if response.status!=status:
        raise RuntimeError((response.status,status))
    return response,json.loads(data) if data and response.getheader("Content-Type","").startswith("application/json") else {}
request("POST",{},401)
headers["Authorization"]="Bearer "+token
r,hello=request("POST",dict(jsonrpc="2.0",id=1,method="initialize",params={
    "protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"check","version":"1"}}),200)
headers["Mcp-Session-Id"]=r.headers["mcp-session-id"]
headers["MCP-Protocol-Version"]=hello["result"]["protocolVersion"]
request("POST",dict(jsonrpc="2.0",method="notifications/initialized"),202)
_,result=request("POST",dict(jsonrpc="2.0",id=2,method="tools/list"),200)
names={t["name"] for t in result["result"]["tools"]}
if names != {"telegram_get_me","telegram_list_chats","telegram_get_chat","telegram_get_messages"}:
    raise RuntimeError("Unexpected tool surface")
_,sample=request("POST",dict(jsonrpc="2.0",id=3,method="tools/call",params={"name":"telegram_get_messages","arguments":{"chat_id":"42"}}),200)
assert "Synthetic message" in str(sample["result"])
request("DELETE",None,200)
print(headers["MCP-Protocol-Version"],len(names),"tools")

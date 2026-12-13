import asyncio
import pytest
from mcp import Client, StdioServerParameters
from telegram_core.accounts import AccountManager
from telegram_core.errors import ConfigurationError


def test_stdio_discovery():
    async def check():
        params = StdioServerParameters(command="telegram-mcp", args=[], env={
            "TELEGRAM_MCP_FILES":"1","TELEGRAM_MCP_ALLOW_WRITES":"1","TELEGRAM_MCP_FILE_PROBE":"1",
            "TELEGRAM_MCP_ENABLE_LIVE":"1"})
        async with Client(params,mode="legacy") as client:
            tools=(await client.list_tools()).tools
            assert {t.name for t in tools} == {"telegram_get_me","telegram_list_chats",
                                               "telegram_get_chat","telegram_get_messages"}
            assert not (await client.list_resources()).resources
            for account in ["personal","test"]:
                for tool in tools:
                    args={"account":account}
                    if tool.name in ("telegram_get_chat","telegram_get_messages"):
                        args["chat_id"]="42"
                    response=await client.call_tool(tool.name,args)
                    assert not response.is_error and account in response.content[0].text
            for name in ["telegram_get_chat","telegram_get_messages"]:
                result=await client.call_tool(name,{"chat_id":"-1001"})
                assert result.is_error
    asyncio.run(check())


@pytest.mark.parametrize("alias", ["personal","test","channel"])
def test_live_accounts_require_opt_in(alias, monkeypatch):
    monkeypatch.delenv("TELEGRAM_MCP_ENABLE_LIVE", raising=False)
    with pytest.raises(ConfigurationError, match="live_profile_requires_operator_opt_in"):
        AccountManager().adapter(alias)


def test_live_stdio_discovery(monkeypatch):
    monkeypatch.setenv("TELEGRAM_MCP_ENABLE_LIVE", "1")

    async def check():
        params = StdioServerParameters(
            command="telegram-mcp-live",
            env={"TELEGRAM_MCP_ENABLE_LIVE": "1", "TELEGRAM_MCP_FILES": "1"},
        )
        async with Client(params, mode="legacy") as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert len(tools) == 17
            assert {"telegram_download_attachment", "telegram_send_document",
                    "telegram_transcribe_voice", "telegram_search_messages"} <= tools

    asyncio.run(check())

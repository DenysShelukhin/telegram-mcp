from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from telegram_mcp import file_probe as fp
from telegram_mcp.server import create_server

from fixture_factory import synthetic_pdf

PDF = synthetic_pdf()
URL = "https://files.oaiusercontent.com/file-test?signature=PRIVATE_TEST_SIGNATURE"


def reference(**changes: Any) -> dict[str, Any]:
    return {"file_id": "file_test", "download_url": URL,
            "file_name": fp.PROBE_NAME, "mime_type": "application/pdf", **changes}


def test_fixture_is_exact_synthetic_pdf() -> None:
    assert PDF.startswith(b"%PDF-1.4")
    assert len(PDF) == fp.PROBE_SIZE
    assert hashlib.sha256(PDF).hexdigest() == fp.PROBE_SHA256


def test_probe_disabled_by_default_and_enabled_schema() -> None:
    async def run() -> None:
        async with Client(create_server()) as client:
            assert not fp.PROBE_TOOLS.intersection(t.name for t in (await client.list_tools()).tools)
            assert not (await client.list_resource_templates()).resource_templates
        async with Client(create_server(file_probe=True)) as client:
            tools = (await client.list_tools()).tools
            assert len(tools) == 12
            tool = next(t for t in tools if t.name == "telegram_file_probe_receive")
            assert tool.meta["openai/fileParams"] == ["file"]
            schema = tool.input_schema
            assert schema["required"] == ["file"]
            file_schema = schema["properties"]["file"]
            assert file_schema["type"] == "object"
            assert file_schema["required"] == ["download_url", "file_id"]
            assert all(file_schema["properties"][p]["type"] == "string"
                       for p in ("download_url", "file_id", "mime_type", "file_name"))
            assert not (await client.list_resources()).resources
    asyncio.run(run())


def test_mcp_receives_and_returns_actual_downloaded_bytes(monkeypatch: Any) -> None:
    calls = []
    def download(file: fp.ChatGPTFile) -> bytes:
        calls.append(file.file_id)
        return PDF
    monkeypatch.setattr(fp, "_download", download)
    async def run() -> None:
        async with Client(create_server(file_probe=True)) as client:
            accepted = await client.call_tool("telegram_file_probe_receive", {"file": reference()})
            assert not accepted.is_error
            info = accepted.structured_content
            assert info["status"] == "received_and_verified"
            assert info["sha256"] == hashlib.sha256(PDF).hexdigest()
            result = await client.call_tool("telegram_file_probe_result", {"receipt": info["receipt"]})
            link = next(c for c in result.content if c.type == "resource_link")
            assert link.mime_type == "application/pdf"
            assert link.size == len(PDF)
            for _ in range(2):
                read = await client.read_resource(link.uri)
                returned = base64.b64decode(read.contents[0].blob, validate=True)
                assert returned == PDF
                assert hashlib.sha256(returned).hexdigest() == info["sha256"]
    asyncio.run(run())
    assert calls == ["file_test"]


def test_no_output_before_upload_and_server_instance_isolation(monkeypatch: Any) -> None:
    monkeypatch.setattr(fp, "_download", lambda _: PDF)
    async def run() -> None:
        async with Client(create_server(file_probe=True)) as first:
            result = await first.call_tool("telegram_file_probe_result", {"receipt": "a" * 32})
            assert result.is_error
            info = (await first.call_tool("telegram_file_probe_receive", {"file": reference()})).structured_content
        async with Client(create_server(file_probe=True)) as second:
            result = await second.call_tool("telegram_file_probe_result", {"receipt": info["receipt"]})
            assert result.is_error
    asyncio.run(run())


@pytest.mark.parametrize("data", [b"%PDF-other", PDF + b"x", PDF.replace(b"Telegram", b"Telegrxm")])
def test_only_fixture_bytes_are_accepted(monkeypatch: Any, data: bytes) -> None:
    monkeypatch.setattr(fp, "_download", lambda _: data)
    probe = fp.FileProbe()
    with pytest.raises(fp.ProbeError, match="probe_(size|sha256)_mismatch"):
        probe.receive(fp.ChatGPTFile(**reference()))
    assert not probe._receipts


def test_bounded_memory_expiry_and_repeated_uploads(monkeypatch: Any) -> None:
    clock = [1.0]
    monkeypatch.setattr(fp.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(fp, "_download", lambda _: PDF)
    probe = fp.FileProbe()
    receipts = [probe.receive(fp.ChatGPTFile(**reference()))["receipt"] for _ in range(5)]
    assert len(probe._receipts) == fp.MAX_RECEIPTS
    assert len(set(receipts)) == 5
    with pytest.raises(fp.ProbeError, match="missing_or_expired"):
        probe.read(receipts[0])
    assert probe.read(receipts[-1]) == PDF
    clock[0] += fp.TTL_SECONDS
    with pytest.raises(fp.ProbeError, match="missing_or_expired"):
        probe.read(receipts[-1])
    assert not probe._receipts


@pytest.mark.parametrize("url", ["http://files.oaiusercontent.com/a", "https://localhost/a",
    "file:///tmp/test.pdf", "https://files.oaiusercontent.com.evil.example/a",
    "https://files.oaiusercontent.com@evil.example/a", "https://files.oaiusercontent.com:444/a",
    "https://127.0.0.1/a", "https://files.oaiusercontent.com/a#fragment",
    "https://files.oaiusercontent.com/a\nAuthorization: secret"])
def test_url_rejected_before_network(monkeypatch: Any, url: str) -> None:
    monkeypatch.setattr(fp.socket, "getaddrinfo", lambda *a, **k: pytest.fail("network must not be used"))
    with pytest.raises(fp.ProbeError, match="probe_url_rejected"):
        fp._download(fp.ChatGPTFile(**reference(download_url=url)))


@pytest.mark.parametrize(("value", "expected"), [
    ("https://unapproved.example/private/PATH_SECRET?token=QUERY_SECRET#FRAGMENT_SECRET",
     {"type": "string", "scheme": "https", "hostname": "unapproved.example"}),
    ("https://USER_SECRET:PASSWORD_SECRET@unapproved.example:443/private/PATH_SECRET?token=QUERY_SECRET",
     {"type": "string", "scheme": "https", "hostname": "unapproved.example"}),
    ("/private/PATH_SECRET/transport-probe.pdf", {"type": "string"}),
    ("file:///private/PATH_SECRET/transport-probe.pdf", {"type": "string", "scheme": "file", "hostname": None}),
    ("https://[::1]/PATH_SECRET?token=QUERY_SECRET", {"type": "string", "scheme": "https", "hostname": "::1"}),
    ("https://[MALFORMED_SECRET", {"type": "string"}),
    ("https://BAD_HOST_SECRET/path", {"type": "string", "scheme": "https", "hostname": None}),
    (None, {"type": "null"}),
    ({"secret": "BODY_SECRET"}, {"type": "object"}),
])
def test_safe_url_shape_never_exposes_sensitive_parts(value: Any, expected: dict[str, Any]) -> None:
    import json
    shape = fp._url_shape(value)
    assert shape == expected
    assert "SECRET" not in json.dumps(shape)


def test_rejected_native_reference_returns_only_safe_shape_over_mcp(monkeypatch: Any, caplog: Any) -> None:
    import json
    monkeypatch.setattr(fp.socket, "getaddrinfo", lambda *a, **k: pytest.fail("must not contact rejected host"))
    unsafe_url = "https://USER_SECRET:PASSWORD_SECRET@unapproved.example/private/PATH_SECRET?token=QUERY_SECRET"
    async def run() -> None:
        async with Client(create_server(file_probe=True)) as client:
            result = await client.call_tool("telegram_file_probe_receive", {"file": reference(download_url=unsafe_url)})
            assert result.is_error
            message = result.content[0].text
            assert "probe_url_rejected" in message
            shape = json.loads(message.split("transport_shape=", 1)[1])
            assert shape == {"file_type": "object", "download_url": {
                "type": "string", "scheme": "https", "hostname": "unapproved.example"}}
            assert "SECRET" not in str(result)
    with caplog.at_level(logging.DEBUG):
        asyncio.run(run())
    assert "SECRET" not in caplog.text


@pytest.mark.parametrize("file", [
    "/private/PATH_SECRET/transport-probe.pdf",
    reference(download_url="/private/PATH_SECRET/transport-probe.pdf"),
])
def test_local_paths_are_not_read_or_echoed(monkeypatch: Any, caplog: Any, file: Any) -> None:
    monkeypatch.setattr(fp.socket, "getaddrinfo", lambda *a, **k: pytest.fail("path must not reach network"))
    async def run() -> None:
        async with Client(create_server(file_probe=True)) as client:
            result = await client.call_tool("telegram_file_probe_receive", {"file": file})
            assert result.is_error
            assert "PATH_SECRET" not in str(result)
    with caplog.at_level(logging.DEBUG):
        asyncio.run(run())
    assert "PATH_SECRET" not in caplog.text


@pytest.mark.parametrize("address", ["127.0.0.1", "192.0.2.1", "169.254.169.254", "::1", "::ffff:127.0.0.1", "224.0.0.1"])
def test_private_dns_rejected(monkeypatch: Any, address: str) -> None:
    monkeypatch.setattr(fp.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))])
    with pytest.raises(fp.ProbeError, match="probe_private_address_rejected"):
        fp._public_address(fp.DOWNLOAD_HOST)


@pytest.mark.parametrize("changes", [{"file_id": ""}, {"file_name": "real.pdf"},
                                       {"mime_type": "image/png"}])
def test_invalid_metadata_does_not_download(monkeypatch: Any, changes: dict[str, Any]) -> None:
    monkeypatch.setattr(fp, "_download", lambda _: pytest.fail("must not download"))
    with pytest.raises(fp.ProbeError):
        fp.FileProbe().receive(fp.ChatGPTFile(**reference(**changes)))


@pytest.mark.parametrize("file_id", [
    "file_test", "file-test", "b9c571e5-2a42-4d87-9a7f-1e3fc95703cd",
    "attachment:synthetic-test", "opaque/diagnostic+reference=1", "../../etc/passwd",
])
def test_opaque_file_ids_are_never_interpreted_as_paths(monkeypatch: Any, file_id: str) -> None:
    calls = []
    def download(file: fp.ChatGPTFile) -> bytes:
        calls.append(file.download_url)
        return PDF
    monkeypatch.setattr(fp, "_download", download)
    probe = fp.FileProbe()
    result = probe.receive(fp.ChatGPTFile(**reference(file_id=file_id)))
    assert result["status"] == "received_and_verified"
    assert result["sha256"] == fp.PROBE_SHA256
    assert calls == [URL]
    assert probe.read(result["receipt"]) == PDF
    assert file_id not in str(result)


@pytest.mark.parametrize("file_id", ["", "   ", "x" * 513, "opaque\nSECRET", "opaque\x7fSECRET"])
def test_invalid_opaque_ids_are_bounded_redacted_and_never_downloaded(monkeypatch: Any, file_id: str) -> None:
    monkeypatch.setattr(fp, "_download", lambda _: pytest.fail("invalid ID must fail before download"))
    with pytest.raises(fp.ProbeError, match="probe_file_reference_rejected") as error:
        fp.FileProbe().receive(fp.ChatGPTFile(**reference(file_id=file_id)))
    assert "SECRET" not in str(error.value)
    assert "PRIVATE_TEST_SIGNATURE" not in str(error.value)


def test_opaque_id_does_not_bypass_url_guard_and_mcp_object_validation(monkeypatch: Any) -> None:
    monkeypatch.setattr(fp.socket, "getaddrinfo", lambda *a, **k: pytest.fail("must not contact unapproved host"))
    async def run() -> None:
        async with Client(create_server(file_probe=True)) as client:
            # A resolved native object with an opaque ID reaches the URL guard.
            result = await client.call_tool("telegram_file_probe_receive", {"file": reference(
                file_id="opaque-synthetic-id", download_url="https://drive.google.com/private?token=SECRET")})
            assert result.is_error
            assert "probe_url_rejected" in str(result)
            assert "probe_file_reference_rejected" not in str(result)
            assert "SECRET" not in str(result)
            # Unresolved filename/URL strings still are not native file objects.
            for file in ["transport-probe.pdf", "https://drive.google.com/private?token=SECRET"]:
                result = await client.call_tool("telegram_file_probe_receive", {"file": file})
                assert result.is_error
                assert "probe_file_object_required" in str(result)
                assert "SECRET" not in str(result)
    asyncio.run(run())


@pytest.mark.parametrize("host", [fp.DOWNLOAD_HOST, fp.NATIVE_DOWNLOAD_HOST])
@pytest.mark.parametrize("authority_suffix", ["", ":443"])
def test_exact_file_origins_preserve_hostname_and_target(host: str, authority_suffix: str) -> None:
    actual_host, target = fp._validate_url(f"https://{host}{authority_suffix}/synthetic?signature=SECRET")
    assert actual_host == host
    assert target == "/synthetic?signature=SECRET"


@pytest.mark.parametrize("authority", [
    "sdmntprnortheu.oaiusercontent.com.evil.example", "evil.sdmntprnortheu.oaiusercontent.com",
    "sdmntprwestus.oaiusercontent.com", "sdmntprnortheu.oaiusercontent.com:444",
    "user:SECRET@sdmntprnortheu.oaiusercontent.com", "sdmntprnortheu.oaiusercontent.com@127.0.0.1",
])
def test_native_origin_has_no_wildcard_port_or_userinfo_exceptions(monkeypatch: Any, authority: str) -> None:
    monkeypatch.setattr(fp.socket, "getaddrinfo", lambda *a, **k: pytest.fail("unapproved authority must not reach DNS"))
    with pytest.raises(fp.ProbeError, match="probe_url_rejected") as error:
        fp._download(fp.ChatGPTFile(**reference(download_url=f"https://{authority}/private?token=SECRET")))
    assert "SECRET" not in str(error.value)


def test_native_download_keeps_tls_hostname_and_content_verification(monkeypatch: Any) -> None:
    connections = fake_connection(monkeypatch, FakeResponse(data=PDF))
    probe = fp.FileProbe()
    result = probe.receive(fp.ChatGPTFile(**reference(file_id="opaque-synthetic-id",
        download_url=f"https://{fp.NATIVE_DOWNLOAD_HOST}/synthetic?signature=SECRET")))
    assert result["sha256"] == fp.PROBE_SHA256
    assert probe.read(result["receipt"]) == PDF
    assert connections[0].host == fp.NATIVE_DOWNLOAD_HOST


def test_network_and_validation_errors_do_not_leak_urls(monkeypatch: Any, caplog: Any) -> None:
    monkeypatch.setattr(fp.socket, "getaddrinfo", lambda *a, **k: (_ for _ in ()).throw(OSError(URL)))
    async def run() -> None:
        async with Client(create_server(file_probe=True)) as client:
            for file in [reference(), reference(file_id=None)]:
                result = await client.call_tool("telegram_file_probe_receive", {"file": file})
                assert result.is_error
                assert "PRIVATE_TEST_SIGNATURE" not in str(result)
    with caplog.at_level(logging.DEBUG):
        asyncio.run(run())
    assert "PRIVATE_TEST_SIGNATURE" not in caplog.text


class FakeResponse:
    def __init__(self, status: int = 200, headers: dict[str, str] | None = None, data: bytes = PDF) -> None:
        self.status = status
        self.headers = headers or {}
        self.data = data
        self.read_count = 0

    def getheader(self, name: str, default: Any = None) -> Any:
        return self.headers.get(name, default)

    def read1(self, size: int) -> bytes:
        self.read_count += 1
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk


def fake_connection(monkeypatch: Any, response: FakeResponse) -> list[Any]:
    connections = []
    class Connection:
        sock = None
        closed = False
        def __init__(self, host: str, **kwargs: Any) -> None:
            self.host = host
            connections.append(self)
        def request(self, method: str, target: str, **kwargs: Any) -> None:
            self.request_data = (method, target, kwargs)
        def getresponse(self) -> FakeResponse:
            return response
        def close(self) -> None:
            self.closed = True
    monkeypatch.setattr(fp, "_public_address", lambda _: "8.8.8.8")
    monkeypatch.setattr(fp.http.client, "HTTPSConnection", Connection)
    return connections


@pytest.mark.parametrize(("response", "error"), [
    (FakeResponse(status=302, headers={"Location": "http://127.0.0.1/secret"}), "redirect_rejected"),
    (FakeResponse(status=403), "download_http_error"),
    (FakeResponse(headers={"Content-Length": "10000000"}), "size_mismatch"),
    (FakeResponse(headers={"Content-Length": "invalid"}), "size_mismatch"),
    (FakeResponse(headers={"Content-Encoding": "gzip"}), "content_encoding_rejected"),
])
def test_http_errors_never_read_body_or_follow_redirects(monkeypatch: Any, response: FakeResponse, error: str) -> None:
    connections = fake_connection(monkeypatch, response)
    with pytest.raises(fp.ProbeError, match=error):
        fp._download(fp.ChatGPTFile(**reference()))
    assert response.read_count == 0
    assert len(connections) == 1
    assert connections[0].closed


def test_https_pins_ip_keeps_tls_hostname_and_bounds_body(monkeypatch: Any) -> None:
    response = FakeResponse(data=PDF + b"x" * 10000)
    connections = fake_connection(monkeypatch, response)
    assert len(fp._download(fp.ChatGPTFile(**reference()))) == fp.PROBE_SIZE + 1
    connection = connections[0]
    assert connection.host == fp.DOWNLOAD_HOST
    assert connection.request_data[0] == "GET"
    pinned = []
    monkeypatch.setattr(fp.socket, "create_connection", lambda *a: pinned.append(a))
    connection._create_connection((fp.DOWNLOAD_HOST, 443), 10)
    assert pinned[0][0] == ("8.8.8.8", 443)
    assert connection.closed


def test_timeout_is_redacted_and_connection_closed(monkeypatch: Any) -> None:
    response = FakeResponse()
    connections = fake_connection(monkeypatch, response)
    monkeypatch.setattr(response, "read1", lambda _: (_ for _ in ()).throw(TimeoutError(URL)))
    with pytest.raises(fp.ProbeError, match="^probe_download_timeout$"):
        fp._download(fp.ChatGPTFile(**reference()))
    assert connections[0].closed


def test_slow_body_has_total_read_deadline(monkeypatch: Any) -> None:
    response = FakeResponse()
    connections = fake_connection(monkeypatch, response)
    ticks = iter([0.0, 0.0, 1.0, 11.0])
    monkeypatch.setattr(fp.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(response, "read1", lambda _: b"x")
    with pytest.raises(fp.ProbeError, match="^probe_download_timeout$"):
        fp._download(fp.ChatGPTFile(**reference()))
    assert connections[0].closed


def test_round_trip_over_real_legacy_streamable_http(monkeypatch: Any) -> None:
    """Exercise the same initialize/tools/call/resources/read path as Tunnel.

    File-host HTTPS is mocked; the local MCP HTTP connection is real. This test
    makes no claim about ChatGPT attachment resolution or download rendering.
    """
    import uvicorn

    monkeypatch.setattr(fp, "_download", lambda _: PDF)
    app = create_server(file_probe=True).streamable_http_app(host="127.0.0.1")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        async def run() -> None:
            async with Client(f"http://127.0.0.1:{port}/mcp", mode="legacy") as client:
                tools = (await client.list_tools()).tools
                assert len(tools) == 12
                received = await client.call_tool("telegram_file_probe_receive", {"file": reference()})
                assert not received.is_error
                info = received.structured_content
                result = await client.call_tool("telegram_file_probe_result", {"receipt": info["receipt"]})
                link = next(c for c in result.content if c.type == "resource_link")
                resource = await client.read_resource(link.uri)
                data = base64.b64decode(resource.contents[0].blob, validate=True)
                assert data == PDF
                assert hashlib.sha256(data).hexdigest() == info["sha256"]
        asyncio.run(run())
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()
    assert not thread.is_alive()


def test_expired_resource_errors_do_not_log_access_uri(monkeypatch: Any, caplog: Any) -> None:
    monkeypatch.setattr(fp, "_download", lambda _: PDF)
    clock = [0.0]
    # Patch only the probe module clock, not the event loop/SDK global time.
    from types import SimpleNamespace
    monkeypatch.setattr(fp, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    async def run() -> None:
        async with Client(create_server(file_probe=True)) as client:
            received = await client.call_tool("telegram_file_probe_receive", {"file": reference()})
            receipt = received.structured_content["receipt"]
            uri = fp.RESOURCE_PREFIX + receipt + "/" + fp.PROBE_NAME
            clock[0] = fp.TTL_SECONDS
            with pytest.raises(Exception, match="probe_receipt_missing_or_expired"):
                await client.read_resource(uri)
            assert uri not in caplog.text
            assert receipt not in caplog.text
    with caplog.at_level(logging.DEBUG):
        asyncio.run(run())

import asyncio

from sled import main as sled_main
from sled.tools import (
    PACK_CATALOG,
    _discover_all_tool_specs,
    get_all_tool_map,
    register_all_tools,
)

try:
    from mcp.server import MCPServer
except ImportError:
    try:
        from mcp.server.fastmcp import FastMCP as MCPServer
    except ImportError:
        from mcp.server.mcpserver import MCPServer


def test_catalog_and_discovery():
    assert "fs" in PACK_CATALOG
    assert "git" in PACK_CATALOG
    assert "system" in PACK_CATALOG

    all_specs = _discover_all_tool_specs()
    assert len(all_specs) >= 60

    tool_map = get_all_tool_map()
    assert "ls" in tool_map
    assert "cat" in tool_map
    assert "grep" in tool_map
    assert "git_status" in tool_map
    assert "ps" in tool_map


def test_mcpserver_registration(tmp_path):
    # Zero-trust verification: with an empty config, 0 tools are registered
    empty_cfg = tmp_path / "empty_sled.toml"
    empty_cfg.write_text("[tools]\nenabled = []\n")
    mcp_empty = MCPServer("TestSledEmpty")
    registered_empty = register_all_tools(mcp_empty, explicit_config=str(empty_cfg))
    assert registered_empty == []

    # With unified [tools].enabled, only requested tools are registered
    active_cfg = tmp_path / "active_sled.toml"
    active_cfg.write_text('[tools]\nenabled = ["ls", "git_status", "ps"]\n')
    mcp = MCPServer("TestSled")
    registered = register_all_tools(mcp, explicit_config=str(active_cfg))
    assert len(registered) == 3
    assert "ls" in registered
    assert "git_status" in registered
    assert "ps" in registered

    # With unified [packs].enabled, all tools in that pack are registered
    pack_cfg = tmp_path / "pack_sled.toml"
    pack_cfg.write_text('[packs]\nenabled = ["system"]\n')
    mcp_pack = MCPServer("TestSledPack")
    registered_pack = register_all_tools(mcp_pack, explicit_config=str(pack_cfg))
    assert len(registered_pack) > 0
    assert "ps" in registered_pack
    assert "uptime" in registered_pack
    assert "ls" not in registered_pack  # from 'fs' pack, not 'system'


def test_serve_http_cli_dispatch(monkeypatch):
    captured = {}

    def fake_run_http_server(
        log_level="INFO",
        explicit_config=None,
        host="127.0.0.1",
        port=8765,
        path="/mcp",
        stateless=False,
        json_response=False,
        token=None,
    ):
        captured.update(
            {
                "log_level": log_level,
                "explicit_config": explicit_config,
                "host": host,
                "port": port,
                "path": path,
                "stateless": stateless,
                "json_response": json_response,
                "token": token,
            }
        )
        return 0

    monkeypatch.setattr(sled_main, "run_http_server", fake_run_http_server)

    rc = sled_main.main(
        [
            "serve",
            "--http",
            "--host",
            "127.0.0.1",
            "--port",
            "9001",
            "--path",
            "/custom",
            "--stateless",
        ]
    )
    assert rc == 0
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 9001
    assert captured["path"] == "/custom"
    assert captured["stateless"] is True
    assert captured["json_response"] is False


def test_bearer_auth_asgi():
    forwarded = []

    async def inner_app(scope, receive, send):
        forwarded.append(scope["type"])
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = sled_main._BearerAuthASGI(inner_app, "secret-token")

    async def run_request(headers):
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            messages.append(msg)

        await middleware({"type": "http", "headers": headers}, receive, send)
        return messages

    # Missing header -> 401
    unauth = asyncio.run(run_request([]))
    assert unauth[0]["status"] == 401
    assert forwarded == []

    # Wrong token -> 401
    wrong = asyncio.run(run_request([(b"authorization", b"Bearer wrong")]))
    assert wrong[0]["status"] == 401
    assert forwarded == []

    # Valid token -> 200 forwarded
    ok = asyncio.run(run_request([(b"authorization", b"Bearer secret-token")]))
    assert ok[0]["status"] == 200
    assert forwarded == ["http"]

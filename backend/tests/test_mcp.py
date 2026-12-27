"""All eight tools through the real Streamable HTTP endpoint, with the official MCP client."""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import anyio
import httpx
import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

BACKEND = Path(__file__).resolve().parents[1]
EIGHT = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
         "track_order", "cancel_order"}


@pytest.fixture(scope="module")
def server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "DB_PATH": str(Path(tempfile.mkdtemp()) / "mcp.db")}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(f"{url}/health", trust_env=False).raise_for_status()
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield url
    proc.terminate()
    proc.wait()


def token(url, **kw):
    body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1000, **kw}
    return httpx.post(f"{url}/api/eval/token", json=body, trust_env=False).json()["token"]


def session(url, tok, steps):
    async def run():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"}, trust_env=False) as http:
            async with streamable_http_client(f"{url}/mcp", http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    return await steps(s)
    return anyio.run(run)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}])
def test_mcp_rejects_bad_auth(server, headers):
    r = httpx.post(f"{server}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers,
                   trust_env=False)
    assert r.status_code == 401


def test_all_eight_tools(server):
    async def steps(s):
        listed = (await s.list_tools()).tools
        assert {t.name for t in listed} == EIGHT
        for t in listed:
            assert t.input_schema["type"] == "object" and t.output_schema
            assert "user" not in t.input_schema["properties"] and "restrictions" not in t.input_schema["properties"]

        async def call(name, **args):
            r = await s.call_tool(name, args)
            assert not r.is_error, r.content[0].text
            return r.structured_content

        assert (await call("search_restaurants", query="dosa"))["restaurants"]
        assert (await call("get_menu", restaurant_id="R001"))["restaurant"]["id"] == "R001"
        assert (await call("add_to_cart", dish_id="D0001", quantity=1))["total"] == 343
        assert (await call("view_cart"))["items"][0]["dish_id"] == "D0001"
        preview = await call("preview_order")
        order = await call("place_order", confirmation_id=preview["confirmation_id"])
        assert (await s.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})).is_error
        assert (await s.call_tool("place_order", {})).is_error
        assert (await call("track_order", order_id=order["order_id"]))["status"] == "PLACED"
        assert (await call("cancel_order", order_id=order["order_id"]))["status"] == "CANCELLED"
        blocked = await s.call_tool("add_to_cart", {"dish_id": "D0002"})
        assert blocked.is_error and "restricted_dish" in blocked.content[0].text
        return order["order_id"]

    order_id = session(server, token(server), steps)

    async def intruder(s):
        assert (await s.call_tool("track_order", {"order_id": order_id})).is_error
        assert (await s.call_tool("cancel_order", {"order_id": order_id})).is_error
        assert (await s.call_tool("view_cart", {})).structured_content["items"] == []

    session(server, token(server), intruder)

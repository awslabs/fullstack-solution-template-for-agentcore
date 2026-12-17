# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""agui-pydantic-agent: MCP Apps pages, page requests and Stop, without AWS.

The Gateway is replaced by an in-process MCP server and the model by a scripted
Pydantic AI FunctionModel.
"""

import asyncio
import importlib
import sys
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("pydantic_ai")
fastmcp = pytest.importorskip("fastmcp")

from pydantic_ai.mcp import MCPToolset  # noqa: E402
from pydantic_ai.models.function import DeltaToolCall, FunctionModel  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
_PATTERN = _ROOT / "patterns" / "agui-pydantic-agent"
URI = "ui://example/page.html"


def _server():
    mcp = fastmcp.FastMCP("example")

    @mcp.tool(meta={"ui": {"resourceUri": URI}})
    def show_page(text: str) -> dict:
        """Show text on a page."""
        return {"text": text}

    @mcp.tool(meta={"ui": {"visibility": ["app"]}})
    def page_only(text: str) -> str:
        """Called by the page only."""
        return text.upper()

    @mcp.resource(URI, mime_type="text/html;profile=mcp-app")
    def page() -> str:
        return "<!doctype html><p>Hello</p>"

    @mcp.resource("ui://example/undeclared.html")
    def undeclared() -> str:
        return "<p>no tool declares this</p>"

    return mcp


@pytest.fixture
def agent_module(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        # The container copies tools/ to agentcore_tools/; do the same here.
        (Path(tmp) / "agentcore_tools").symlink_to(_ROOT / "tools")
        for path in (tmp, str(_PATTERN.parent), str(_PATTERN)):
            monkeypatch.syspath_prepend(path)
        for name in list(sys.modules):
            if name in ("agent", "tools", "utils") or name.startswith(
                ("tools.", "utils.")
            ):
                monkeypatch.delitem(sys.modules, name)
        module = importlib.import_module("agent")
        monkeypatch.setattr(module, "extract_user_id_from_context", lambda _: "u1")
        server = _server()
        monkeypatch.setattr(
            module,
            "create_gateway_toolset",
            lambda _user: MCPToolset(server, id="gateway"),
        )
        yield module


def _payload(**forwarded):
    return {
        "threadId": "s1",
        "runId": "r1",
        "messages": []
        if forwarded
        else [{"id": "m1", "role": "user", "content": "hi"}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": forwarded,
    }


def _run(module, payload):
    async def go():
        return [e async for e in module.invocations(payload, None)]

    return asyncio.run(go())


def test_page_tool_result_carries_its_tool_call_id(agent_module, monkeypatch):
    seen_tools = []

    async def model(messages, info):
        seen_tools.extend(t.name for t in info.function_tools)
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(name="gateway_show_page", json_args='{"text": "x"}')
            }
        else:
            yield "Shown."

    monkeypatch.setattr(agent_module, "MODEL", FunctionModel(stream_function=model))
    events = _run(agent_module, _payload())

    assert "gateway_show_page" in seen_tools
    assert (
        "gateway_page_only" not in seen_tools
    )  # app-only tools stay away from the model
    [result] = [e for e in events if e["type"] == "TOOL_CALL_RESULT"]
    [page] = [e for e in events if e["type"] == "ACTIVITY_SNAPSHOT"]
    assert page["activityType"] == "mcp-apps"
    assert page["content"]["toolCallId"] == result["toolCallId"]
    assert page["content"]["serverId"] == "gateway"
    assert page["content"]["resourceUri"] == URI
    assert page["content"]["toolInput"] == {"text": "x"}
    assert events[-1]["type"] == "RUN_FINISHED"


def _proxy(module, method, **params):
    request = {"serverId": "gateway", "method": method, "params": params}
    events = _run(module, _payload(__proxiedMCPRequest=request))
    assert [e["type"] for e in events] == ["RUN_STARTED", "RUN_FINISHED"]
    return events[-1]["result"]


def test_page_requests_are_answered_without_the_model(agent_module, monkeypatch):
    async def no_model(messages, info):
        raise AssertionError("the model must not run for page requests")
        yield ""  # pragma: no cover

    monkeypatch.setattr(agent_module, "MODEL", FunctionModel(stream_function=no_model))

    page = _proxy(agent_module, "resources/read", uri=URI)
    assert page["contents"][0]["text"] == "<!doctype html><p>Hello</p>"
    assert page["contents"][0]["mimeType"] == "text/html;profile=mcp-app"

    called = _proxy(
        agent_module, "tools/call", name="page_only", arguments={"text": "a"}
    )
    assert called["isError"] is False
    assert called["content"][0]["text"] == "A"

    for method, params in [
        ("resources/read", {"uri": "ui://example/undeclared.html"}),
        ("resources/read", {"uri": "https://example.com/x"}),
        ("tools/call", {"name": "missing"}),
        ("prompts/get", {"name": "x"}),
    ]:
        assert "error" in _proxy(agent_module, method, **params)


def test_gateway_target_prefix_is_resolved(agent_module):
    from tools.mcp_apps import resolve_tool_name

    names = ["qr___render_qr", "qr___generate_qr", "other___x", "more___x"]
    assert resolve_tool_name(names, "render_qr") == "qr___render_qr"
    assert resolve_tool_name(names, "qr___render_qr") == "qr___render_qr"
    assert resolve_tool_name(names, "x") is None  # ambiguous
    assert resolve_tool_name(names, "missing") is None


def test_cancel_request_stops_the_running_agent(agent_module, monkeypatch):
    started = asyncio.Event()

    async def slow(messages, info):
        started.set()
        await asyncio.sleep(30)
        yield "too late"

    monkeypatch.setattr(agent_module, "MODEL", FunctionModel(stream_function=slow))

    async def go():
        async def collect():
            return [e async for e in agent_module.invocations(_payload(), None)]

        run = asyncio.create_task(collect())
        await started.wait()
        cancel = [
            e
            async for e in agent_module.invocations(
                _payload(action="cancel", message="shown"), None
            )
        ]
        return cancel, await asyncio.wait_for(run, 5)

    cancel, events = asyncio.run(go())
    assert cancel == [{"cancelled": True}]
    assert events[-1]["type"] == "RUN_FINISHED"
    assert "too late" not in str(events)
    assert agent_module.running == {}


def test_history_is_kept_on_the_server_per_user(agent_module, monkeypatch):
    seen = []

    async def model(messages, info):
        seen.append(
            [
                p.content
                for m in messages
                for p in m.parts
                if p.part_kind == "user-prompt"
            ]
        )
        yield f"reply {len(seen)}"

    monkeypatch.setattr(agent_module, "MODEL", FunctionModel(stream_function=model))

    def turn(user, text):
        monkeypatch.setattr(
            agent_module, "extract_user_id_from_context", lambda _: user
        )
        payload = _payload()  # like the chat: only the new message, no history
        payload["messages"] = [{"id": text, "role": "user", "content": text}]
        return _run(agent_module, payload)

    turn("u1", "first")
    events = turn("u1", "second")
    assert events[-1]["type"] == "RUN_FINISHED"
    assert seen[-1] == ["first", "second"]

    # Another user who sends the same threadId does not get u1's conversation.
    events = turn("u2", "third")
    assert events[-1]["type"] == "RUN_ERROR"
    assert seen[-1] == ["first", "second"]

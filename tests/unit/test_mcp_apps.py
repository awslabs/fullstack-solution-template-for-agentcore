# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for patterns/utils/mcp_apps.py."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "patterns"))
from utils import mcp_apps  # noqa: E402

URI = "ui://example/page.html"


class _Page(list):
    pagination_token = None


def _tool(name, ui=None, client=None):
    meta = {"ui": ui} if ui is not None else {}
    return SimpleNamespace(
        mcp_tool=SimpleNamespace(name=name, meta=meta), mcp_client=client
    )


class _Client:
    def __init__(self, tools=()):
        self.tools = list(tools)
        self.called = []

    def list_tools_sync(self, token=None, *, tool_filters=None):
        return _Page(self.tools)

    def read_resource_sync(self, uri):
        return SimpleNamespace(
            contents=[SimpleNamespace(text="<p>x</p>", blob=None, meta=None)]
        )

    def call_tool_sync(self, tool_use_id, name, arguments):
        self.called.append(name)
        return {"content": [{"text": "ok"}], "status": "success"}


def _handle(client, method, **params):
    request = {"method": method, "serverId": "gateway", "params": params}
    return mcp_apps._handle({"gateway": client}, request, None)


def test_reads_only_declared_ui_pages():
    client = _Client([_tool("show", {"resourceUri": URI})])
    assert (
        _handle(client, "resources/read", uri=URI)["contents"][0]["text"] == "<p>x</p>"
    )
    for uri in ("ui://other/page.html", "https://example.com/x"):
        with pytest.raises(mcp_apps.ProxyError):
            _handle(client, "resources/read", uri=uri)


def test_page_calls_only_app_visible_tools():
    client = _Client(
        [
            _tool("sort", {"visibility": ["app"]}),
            _tool("show", {"resourceUri": URI, "visibility": ["model"]}),
        ]
    )
    _handle(client, "tools/call", name="sort", arguments={})
    assert client.called == ["sort"]
    with pytest.raises(mcp_apps.ProxyError):
        _handle(client, "tools/call", name="show")
    with pytest.raises(mcp_apps.ProxyError):
        _handle(client, "prompts/get", name="x")


def test_gateway_prefix_is_mapped_and_ambiguity_refused(caplog):
    client = _Client([_tool("t___sort"), _tool("t___show")])
    with caplog.at_level("INFO"):
        _handle(client, "tools/call", name="sort")
    assert client.called == ["t___sort"]
    assert "resolved=t___sort" in caplog.text
    client.tools.append(_tool("u___sort"))
    with pytest.raises(mcp_apps.ProxyError):
        _handle(client, "tools/call", name="sort")


def test_result_keeps_structured_content():
    result = {"content": [{"text": "a"}], "structuredContent": {"n": 1}}
    out = mcp_apps.to_call_tool_result(result)
    assert out["structuredContent"] == {"n": 1} and out["isError"] is False


def test_refusal_is_returned_as_an_error_answer():
    answer = asyncio.run(
        mcp_apps.answer_proxied_request({"gateway": _Client()}, {"method": "x"})
    )
    assert "error" in answer


def test_page_tool_result_is_kept_and_app_only_tools_are_hidden():
    reject = mcp_apps.MODEL_TOOL_FILTERS["rejected"][0]
    assert reject(_tool("sort", {"visibility": ["app"]}))
    assert not reject(_tool("show", {"resourceUri": URI}))

    client = _Client()
    tool = _tool("show", {"resourceUri": URI}, client)
    apps = mcp_apps.McpApps({"gateway": client})
    assert apps.page_tool_names({"show": tool, "other": _tool("other")}) == ["show"]

    result = {"content": [{"text": "a"}], "structuredContent": {"n": 1}}
    event = SimpleNamespace(
        selected_tool=tool,
        tool_use={"toolUseId": "tu1", "input": {"a": 1}},
        result=result,
    )
    apps._on_after_tool_call(event)
    (page,) = apps.pop_pages()
    assert page["serverId"] == "gateway" and page["toolInput"] == {"a": 1}
    assert page["result"]["structuredContent"] == {"n": 1}
    assert len(page["result"]["content"]) == 1  # the notice is for the model only
    assert result["content"][-1]["text"] == mcp_apps.PAGE_SHOWN_NOTICE
    assert apps.pop_pages() == []

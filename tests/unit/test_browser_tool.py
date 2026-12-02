# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the browser tool of the strands-browser-agent pattern."""

import asyncio
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / "patterns" / "strands-browser-agent")
)

browser = pytest.importorskip("browser")


class FakeClient:
    """BrowserClient stand-in that starts a session when asked for a URL too early, like the real one."""

    sessions = 0
    stopped = 0

    def __init__(self, region):
        self.session_id = None

    def start(self, **_):
        FakeClient.sessions += 1
        self.session_id = f"s{FakeClient.sessions}"

    def generate_ws_headers(self):
        return "wss://x", {}

    def generate_live_view_url(self, expires):
        if not self.session_id:
            self.start()
        return f"https://live/{self.session_id}"

    def stop(self):
        FakeClient.stopped += 1


def make_page(url="https://example.com"):
    page = mock.MagicMock(url=url)
    for name in ("goto", "wait_for_load_state", "click", "close", "bring_to_front"):
        setattr(page, name, mock.AsyncMock())
    page.evaluate = mock.AsyncMock(return_value=42)
    page.context = mock.MagicMock(new_page=mock.AsyncMock(side_effect=make_page))
    return page


class Harness:
    """Runs the tool as the agent would: a fresh tool per turn, one call after another."""

    def __init__(self):
        FakeClient.sessions = FakeClient.stopped = 0
        self.first_tab = make_page()
        self.pw = mock.MagicMock(stop=mock.AsyncMock())
        self.cdp = mock.MagicMock(
            contexts=[mock.MagicMock(pages=[self.first_tab])], close=mock.AsyncMock()
        )
        self.first_tab.context.pages = [self.first_tab]
        self.cdp.contexts[0].new_page = self.first_tab.context.new_page
        self.pw.chromium.connect_over_cdp = mock.AsyncMock(return_value=self.cdp)
        self.agent = mock.MagicMock()
        self.tool = browser.create_browser_tool("us-east-1")
        self.events = []

    def call(self, **action):
        async def run():
            ctx = mock.MagicMock(agent=self.agent)
            with (
                mock.patch.object(browser, "BrowserClient", FakeClient),
                mock.patch.object(
                    browser,
                    "async_playwright",
                    lambda: mock.MagicMock(start=mock.AsyncMock(return_value=self.pw)),
                ),
            ):
                out = [
                    e async for e in self.tool._tool_func(tool_context=ctx, **action)
                ]
            self.events += out
            return out[-1]

        return asyncio.run(run())


def text(result):
    return result["content"][0]["text"]


def test_live_view_is_signed_once_after_the_session_started():
    h = Harness()
    h.call(action="init_session", description="d")
    live = [e for e in h.events if e.get("type") == "browser_live_view"]
    assert [e["live_view_url"] for e in live] == ["https://live/s1"]
    assert FakeClient.sessions == 1


def test_agent_works_in_the_first_tab():
    h = Harness()
    h.call(action="init_session")
    assert text(h.call(action="evaluate", script="1+1")) == "Evaluation result: 42"
    h.first_tab.evaluate.assert_awaited_once_with("1+1")
    h.first_tab.context.new_page.assert_not_awaited()


def test_actions_need_a_session_and_only_one_session_per_turn():
    h = Harness()
    assert h.call(action="navigate", url="https://example.com")["status"] == "error"
    h.call(action="init_session")
    assert h.call(action="init_session")["status"] == "error"
    assert FakeClient.sessions == 1


def test_navigate_and_tabs():
    h = Harness()
    h.call(action="init_session")
    assert (
        text(h.call(action="navigate", url="https://a.test"))
        == "Navigated to https://a.test"
    )
    assert "tab_2" in text(h.call(action="new_tab"))
    assert h.call(action="new_tab", tab_id="tab_2")["status"] == "error"
    tabs = text(h.call(action="list_tabs"))
    assert '"main"' in tabs and '"tab_2"' in tabs
    assert text(h.call(action="switch_tab", tab_id="main")) == "Switched to tab: main"
    assert text(h.call(action="close_tab", tab_id="tab_2")) == "Closed tab: tab_2"
    assert h.call(action="switch_tab", tab_id="nope")["status"] == "error"


def test_page_errors_are_returned_to_the_model():
    h = Harness()
    h.call(action="init_session")
    h.first_tab.click.side_effect = RuntimeError("no such element")
    result = h.call(action="click", selector="#x")
    assert result == {
        "status": "error",
        "content": [{"text": "Error: no such element"}],
    }


def test_session_stops_on_close_and_at_the_end_of_the_turn():
    h = Harness()
    h.call(action="init_session")
    assert text(h.call(action="close")) == "Browser closed"
    assert FakeClient.stopped == 1
    h.cdp.close.assert_awaited_once()
    h.pw.stop.assert_awaited_once()

    h = Harness()  # a turn that never calls close
    h.call(action="init_session")
    (_, end_of_turn), _ = h.agent.hooks.add_callback.call_args
    asyncio.run(end_of_turn(None))
    assert FakeClient.stopped == 1

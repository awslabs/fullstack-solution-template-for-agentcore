"""Browser tool on AgentCore Browser: Playwright over CDP, plus a live view URL for the chat."""

import json
import os
import time
from typing import Any, Literal

from bedrock_agentcore.tools.browser_client import BrowserClient
from playwright.async_api import async_playwright
from strands import ToolContext, tool
from strands.hooks import AfterInvocationEvent

# Must match VIEWPORT in frontend/src/components/chat/ChatMessage.tsx.
VIEWPORT = {"width": 1380, "height": 720}

Action = Literal[
    "init_session", "list_local_sessions", "navigate", "click", "type", "evaluate",
    "press_key", "get_text", "get_html", "screenshot", "refresh", "back", "forward",
    "new_tab", "switch_tab", "close_tab", "list_tabs", "get_cookies", "set_cookies",
    "network_intercept", "execute_cdp", "close",
]  # fmt: skip


def create_browser_tool(region: str):
    """Return the `browser` tool; it streams the live view URL when the session starts."""
    s: dict[str, Any] = {}  # the turn's session: client, pw, browser, tabs, active

    async def close():
        try:
            if "browser" in s:
                await s["browser"].close()
            if "pw" in s:
                await s["pw"].stop()
        finally:
            s.pop("client").stop()
            s.clear()

    async def end_of_turn(_event):
        if s:
            await close()

    @tool(name="browser", context=True)
    async def browser_tool(
        action: Action,
        tool_context: ToolContext,
        description: str = "",
        url: str = "",
        selector: str = "",
        text: str = "",
        script: str = "",
        key: str = "",
        tab_id: str = "",
        path: str = "",
        pattern: str = "",
        method: str = "",
        params: dict | None = None,
        cookies: list[dict] | None = None,
    ):
        """Browser automation on an AgentCore Browser session, one session per turn.

        Start with action init_session (description: what the session is for), then use the
        other actions. Fields used per action: navigate (url), click (selector), type
        (selector, text), evaluate (script), press_key (key), get_text (selector), get_html
        (selector, optional), screenshot (path, optional), new_tab (tab_id, optional),
        switch_tab (tab_id), close_tab (tab_id, optional), set_cookies (cookies),
        network_intercept (pattern), execute_cdp (method, params). The other actions take no
        fields: list_local_sessions, refresh, back, forward, list_tabs, get_cookies, close.
        Tab "main" is the session's first tab. Call close when done.
        """
        try:
            if action == "init_session":
                if s:
                    raise RuntimeError("Session already exists")
                s["client"] = client = BrowserClient(region=region)
                client.start(session_timeout_seconds=900, viewport=VIEWPORT)
                tool_context.agent.hooks.add_callback(AfterInvocationEvent, end_of_turn)
                # Signed once, after start(): generate_live_view_url starts a new session otherwise.
                yield {
                    "type": "browser_live_view",
                    "live_view_url": client.generate_live_view_url(expires=300),
                }
                s["pw"] = await async_playwright().start()
                ws_url, headers = client.generate_ws_headers()
                s["browser"] = await s["pw"].chromium.connect_over_cdp(
                    endpoint_url=ws_url, headers=headers
                )
                # Work in the session's first tab, which is the one the live view shows.
                context = s["browser"].contexts[0]
                page = context.pages[0] if context.pages else await context.new_page()
                s["tabs"], s["active"] = {"main": page}, "main"
                result = f"Initialized session: {description}"
            elif action == "list_local_sessions":
                result = json.dumps({"sessions": ["main"] if s else []})
            elif "tabs" not in s:
                raise RuntimeError("No browser session. Call init_session first.")
            elif action == "close":
                await close()
                result = "Browser closed"
            else:
                tabs, page = s["tabs"], s["tabs"][s["active"]]
                context = page.context
                if action == "navigate":
                    await page.goto(url)
                    await page.wait_for_load_state("networkidle")
                    result = f"Navigated to {url}"
                elif action == "click":
                    await page.click(selector)
                    result = f"Clicked element: {selector}"
                elif action == "type":
                    await page.fill(selector, text)
                    result = f"Typed '{text}' into {selector}"
                elif action == "evaluate":
                    result = f"Evaluation result: {await page.evaluate(script)}"
                elif action == "press_key":
                    await page.keyboard.press(key)
                    result = f"Pressed key: {key}"
                elif action == "get_text":
                    result = f"Text content: {await page.text_content(selector)}"
                elif action == "get_html":
                    html = await (
                        page.inner_html(selector, timeout=5000)
                        if selector
                        else page.content()
                    )
                    result = html[:1000] + "..." if len(html) > 1000 else html
                elif action == "screenshot":
                    path = path or f"screenshots/screenshot_{int(time.time())}.png"
                    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                    await page.screenshot(path=path)
                    result = f"Screenshot saved as {path}"
                elif action == "refresh":
                    await page.reload()
                    result = "Page refreshed"
                elif action == "back":
                    await page.go_back()
                    result = "Navigated back"
                elif action == "forward":
                    await page.go_forward()
                    result = "Navigated forward"
                elif action == "new_tab":
                    tab_id = tab_id or f"tab_{len(tabs) + 1}"
                    if tab_id in tabs:
                        raise RuntimeError(f"Tab with ID {tab_id} already exists")
                    tabs[tab_id], s["active"] = await context.new_page(), tab_id
                    result = f"Created new tab with ID: {tab_id} and switched active tab to {tab_id}."
                elif action in ("switch_tab", "close_tab"):
                    tab_id = tab_id or s["active"]
                    if tab_id not in tabs:
                        raise RuntimeError(
                            f"Tab with ID '{tab_id}' not found. Available tabs: {list(tabs)}"
                        )
                    if action == "switch_tab":
                        s["active"] = tab_id
                        await tabs[tab_id].bring_to_front()
                        result = f"Switched to tab: {tab_id}"
                    else:
                        await tabs.pop(tab_id).close()
                        s["active"] = next(iter(tabs), None)
                        result = f"Closed tab: {tab_id}"
                elif action == "list_tabs":
                    result = json.dumps(
                        {
                            t: {"url": p.url, "active": t == s["active"]}
                            for t, p in tabs.items()
                        },
                        indent=2,
                    )
                elif action == "get_cookies":
                    result = json.dumps(await context.cookies(), indent=2)
                elif action == "set_cookies":
                    await context.add_cookies(cookies or [])
                    result = "Cookies set successfully"
                elif action == "network_intercept":
                    await page.route(pattern, lambda route: route.continue_())
                    result = f"Network interception set for {pattern}"
                else:  # execute_cdp
                    cdp = await context.new_cdp_session(page)
                    result = json.dumps(await cdp.send(method, params or {}), indent=2)
            yield {"status": "success", "content": [{"text": result}]}
        except Exception as e:
            if action == "init_session" and "client" in s and "tabs" not in s:
                await close()  # do not leave a half-started session behind
            yield {"status": "error", "content": [{"text": f"Error: {e}"}]}

    return browser_tool

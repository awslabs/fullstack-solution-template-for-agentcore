"""MCP Apps for Strands agents: interactive pages declared by MCP tools.

A tool declares a page with `_meta.ui.resourceUri` (a `ui://` URI). When such a tool
returns, `McpApps` keeps the page for the pattern to send to the chat. The chat then
asks the agent to read the page and to run the page's own tool calls, which
`answer_proxied_request` answers without calling the model.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Mapping

logger = logging.getLogger(__name__)

PROXY_METHODS = ("resources/read", "tools/call")
MCP_APP_MIME_TYPE = "text/html;profile=mcp-app"
PAGE_SHOWN_NOTICE = (
    "An interactive page for this result is now displayed to the user in the chat. "
    "Tell the user it was shown. Do not repeat the data in the page."
)


class ProxyError(Exception):
    """A proxied request that was refused or failed. The message is safe to show."""


def _tool_ui(tool: Any) -> Mapping[str, Any]:
    meta = getattr(getattr(tool, "mcp_tool", None), "meta", None) or {}
    ui = meta.get("ui")
    return ui if isinstance(ui, Mapping) else {}


def _visible_to(ui: Mapping[str, Any], audience: str) -> bool:
    """Visibility is absent (everyone) or lists the audience ("model" or "app")."""
    visibility = ui.get("visibility")
    return visibility is None or (
        isinstance(visibility, list) and audience in visibility
    )


def _hide_app_only_tools(tool: Any, **kwargs: Any) -> bool:
    return not _visible_to(_tool_ui(tool), "model")


# Pass as MCPClient(tool_filters=...) so the model never sees app-only tools.
MODEL_TOOL_FILTERS = {"rejected": [_hide_app_only_tools]}


def to_call_tool_result(result: Any) -> dict[str, Any] | None:
    """Strands tool result -> MCP CallToolResult (text blocks and structuredContent)."""
    if not isinstance(result, Mapping):
        return None
    out: dict[str, Any] = {
        "content": [
            {"type": "text", "text": str(b["text"])}
            for b in result.get("content") or []
            if isinstance(b, Mapping) and "text" in b
        ],
        "isError": result.get("status") == "error" or bool(result.get("isError")),
    }
    if isinstance(result.get("structuredContent"), Mapping):
        out["structuredContent"] = dict(result["structuredContent"])
    return out


class McpApps:
    """Agent hook that collects the pages of tools that declare one.

    `servers` maps a server id to the MCPClient the agent uses for it. `pages` holds
    one entry per finished page tool call, keyed by tool use id: the resource URI,
    server id, tool input and the full MCP result the page needs.
    """

    def __init__(self, servers: Mapping[str, Any]) -> None:
        self.servers = servers
        self.pages: dict[str, dict[str, Any]] = {}

    def register_hooks(self, registry: Any, **kwargs: Any) -> None:
        from strands.hooks import AfterToolCallEvent

        registry.add_callback(AfterToolCallEvent, self._on_after_tool_call)

    def _page_of(self, tool: Any) -> tuple[str, str] | None:
        """(resource URI, server id) if the tool has a page the model may use."""
        ui = _tool_ui(tool)
        uri = ui.get("resourceUri")
        client = getattr(tool, "mcp_client", None)
        server_id = next((s for s, c in self.servers.items() if c is client), None)
        if server_id and isinstance(uri, str) and uri.startswith("ui://"):
            if _visible_to(ui, "model"):
                return uri, server_id
        return None

    def page_tool_names(self, tool_registry: Mapping[str, Any]) -> list[str]:
        return [n for n, t in tool_registry.items() if self._page_of(t)]

    def _on_after_tool_call(self, event: Any) -> None:
        page = self._page_of(event.selected_tool)
        result = to_call_tool_result(event.result)
        if page is None or result is None:
            return
        tool_use = event.tool_use
        self.pages[tool_use["toolUseId"]] = {
            "resourceUri": page[0],
            "serverId": page[1],
            "toolInput": dict(tool_use.get("input") or {}),
            "toolCallId": tool_use["toolUseId"],
            "result": result,
        }
        event.result["content"].append({"text": PAGE_SHOWN_NOTICE})

    def pop_pages(self) -> list[dict[str, Any]]:
        pages = list(self.pages.values())
        self.pages.clear()
        return pages


# --- requests from pages ------------------------------------------------------


def _list_tools(client: Any) -> list[Any]:
    """All tools of the server, including app-only ones."""
    tools: list[Any] = []
    token = None
    while True:
        page = client.list_tools_sync(token, tool_filters={})
        tools.extend(page)
        token = getattr(page, "pagination_token", None)
        if token is None:
            return tools


def _read_resource(client: Any, params: Mapping[str, Any]) -> dict:
    uri = params.get("uri")
    if not isinstance(uri, str) or not uri.startswith("ui://"):
        raise ProxyError("Only ui:// resources can be read")
    if uri not in {_tool_ui(t).get("resourceUri") for t in _list_tools(client)}:
        raise ProxyError("This resource is not declared by a tool of the server")
    for content in client.read_resource_sync(uri).contents:
        text = getattr(content, "text", None)
        blob = getattr(content, "blob", None)
        if text is None and blob is None:
            continue
        key, value = ("text", text) if text is not None else ("blob", blob)
        out: dict[str, Any] = {"uri": uri, "mimeType": MCP_APP_MIME_TYPE, key: value}
        if getattr(content, "meta", None):
            out["_meta"] = content.meta
        return {"contents": [out]}
    raise ProxyError("The resource has no content")


def _resolve_tool(tools: list[Any], name: str) -> Any:
    """The tool a page means by `name`; None if unknown or ambiguous.

    AgentCore Gateway lists MCP server target tools as `<target>___<name>`, so when
    no tool matches exactly, the part after `___` is compared.
    """
    exact = [t for t in tools if t.mcp_tool.name == name]
    matches = exact or [t for t in tools if t.mcp_tool.name.partition("___")[2] == name]
    return matches[0] if len(matches) == 1 else None


def _call_tool(client: Any, params: Mapping[str, Any]) -> dict:
    name = params.get("name")
    arguments = params.get("arguments")
    if not isinstance(name, str) or not (
        arguments is None or isinstance(arguments, Mapping)
    ):
        raise ProxyError("Invalid tools/call parameters")
    tool = _resolve_tool(_list_tools(client), name)
    if tool is None:
        raise ProxyError("Unknown tool")
    if not _visible_to(_tool_ui(tool), "app"):
        raise ProxyError("This tool is not available to pages")
    logger.info("MCP Apps tools/call resolved=%s", tool.mcp_tool.name)
    result = client.call_tool_sync(
        f"proxy-{uuid.uuid4().hex}", tool.mcp_tool.name, dict(arguments or {})
    )
    converted = to_call_tool_result(result)
    if converted is None:
        raise ProxyError("The tool result could not be returned")
    return converted


def _handle(servers: Mapping[str, Any], request: Any, actor_id: str | None) -> dict:
    if not isinstance(request, Mapping) or request.get("method") not in PROXY_METHODS:
        raise ProxyError("Method not allowed for pages")
    params = request.get("params") or {}
    client = servers.get(request.get("serverId"))
    if not isinstance(params, Mapping) or client is None:
        raise ProxyError("Invalid request")
    method = request["method"]
    logger.info(
        "MCP Apps %s server=%s target=%s actor=%s",
        method,
        request["serverId"],
        repr(str(params.get("uri") or params.get("name"))[:200]),
        actor_id,
    )
    if method == "resources/read":
        return _read_resource(client, params)
    return _call_tool(client, params)


async def answer_proxied_request(
    servers: Mapping[str, Any], request: Any, actor_id: str | None = None
) -> dict[str, Any]:
    """The MCP result for one request from a page, or {"error": message}.

    The MCPClients in `servers` must be started.
    """
    try:
        return await asyncio.to_thread(_handle, servers, request, actor_id)
    except ProxyError as exc:
        return {"error": str(exc)}
    except Exception:
        logger.exception("MCP Apps proxied request failed")
        return {"error": "MCP request failed"}

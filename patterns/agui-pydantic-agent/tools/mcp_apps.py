"""MCP Apps requests from pages, answered with Pydantic AI's MCPToolset.

Pydantic AI does the agent side itself: `MCPToolset` hides app-only tools from the
model, and `AGUIAdapter` sends an `ACTIVITY_SNAPSHOT` (`activityType` `mcp-apps`)
after a tool with a page returns. This module answers the page's own requests, which
the chat sends as a run with `forwardedProps.__proxiedMCPRequest`, with the same
rules as `patterns/utils/mcp_apps.py` uses for the Strands patterns.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from pydantic_ai.mcp import MCPError, MCPToolset

logger = logging.getLogger(__name__)

PROXY_METHODS = ("resources/read", "tools/call")


class ProxyError(Exception):
    """A proxied request that was refused. The message is safe to show."""


def _ui(tool: Any) -> Mapping[str, Any]:
    ui = (getattr(tool, "meta", None) or {}).get("ui")
    return ui if isinstance(ui, Mapping) else {}


def resolve_tool_name(names: list[str], name: str) -> str | None:
    """The tool a page means by `name`; None if unknown or ambiguous.

    AgentCore Gateway lists MCP server target tools as `<target>___<name>`, so when
    no tool matches exactly, the part after `___` is compared.
    """
    if name in names:
        return name
    matches = [n for n in names if n.partition("___")[2] == name]
    return matches[0] if len(matches) == 1 else None


async def _handle(server: MCPToolset, method: str, params: Mapping[str, Any]) -> dict:
    tools = await server.list_tools()
    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.startswith("ui://"):
            raise ProxyError("Only ui:// resources can be read")
        # MCPToolset reads any resource; a page may only read pages its tools declare.
        if uri not in {_ui(t).get("resourceUri") for t in tools}:
            raise ProxyError("This resource is not declared by a tool of the server")
        return await server.read_resource_for_app(uri)

    name = params.get("name")
    arguments = params.get("arguments")
    if not isinstance(name, str) or not (
        arguments is None or isinstance(arguments, Mapping)
    ):
        raise ProxyError("Invalid tools/call parameters")
    resolved = resolve_tool_name([t.name for t in tools], name)
    if resolved is None:
        raise ProxyError("Unknown tool")
    # call_tool_for_app refuses tools whose `_meta.ui.visibility` leaves out "app".
    return await server.call_tool_for_app(resolved, dict(arguments or {}))


async def answer_proxied_request(
    servers: Mapping[str, MCPToolset], request: Any, actor_id: str | None = None
) -> dict[str, Any]:
    """The MCP result for one request from a page, or {"error": message}."""
    if not isinstance(request, Mapping) or request.get("method") not in PROXY_METHODS:
        return {"error": "Method not allowed for pages"}
    params = request.get("params") or {}
    server = servers.get(request.get("serverId"))
    if not isinstance(params, Mapping) or server is None:
        return {"error": "Invalid request"}
    method = request["method"]
    logger.info(
        "MCP Apps %s server=%s target=%s actor=%s",
        method,
        request["serverId"],
        repr(str(params.get("uri") or params.get("name"))[:200]),
        actor_id,
    )
    try:
        async with server:
            return await _handle(server, method, params)
    except ProxyError as exc:
        return {"error": str(exc)}
    except MCPError as exc:
        return {"error": exc.message}
    except Exception:
        logger.exception("MCP Apps proxied request failed")
        return {"error": "MCP request failed"}

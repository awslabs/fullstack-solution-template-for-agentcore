# MCP Apps

[MCP Apps](https://github.com/modelcontextprotocol/ext-apps) let an MCP tool return an interactive page, such as a form or a visualization, instead of text only. The `strands-single-agent`, `agui-strands-agent` and `agui-pydantic-agent` patterns show the page under the tool call in the chat. This is the host side of the [2026-01-26 specification](https://github.com/modelcontextprotocol/ext-apps/blob/ea3e9d0e624a20bc1c51310292f09d9b8ed17161/specification/2026-01-26/apps.mdx).

## Pieces

- **Shared module** (`patterns/utils/mcp_apps.py`): all MCP Apps logic for the agent side, so a pattern only wires it in. It holds the `McpApps` hook, `MODEL_TOOL_FILTERS` and `answer_proxied_request`.
- **Page event**: when a tool that declares `_meta.ui.resourceUri` (a `ui://` URI) returns, the `McpApps` hook keeps the tool result, the `resourceUri` and the `serverId`. The pattern sends them to the chat as an AG-UI `ACTIVITY_SNAPSHOT` (`activityType` `mcp-apps`) in `agui-strands-agent`, and as a `mcpApp` stream event in `strands-single-agent`. The text the model reads ends with a note that the page was shown to the user.
- **Page-call route**: the chat asks the agent for the page, and for the page's own `resources/read` and `tools/call` requests, with a run that carries `forwardedProps.__proxiedMCPRequest` (`agui-strands-agent`) or a request with `action: "mcp_proxy"` (`strands-single-agent`). `answer_proxied_request` answers it without calling the model, using the Gateway MCP client.
- **Tool filter**: `MODEL_TOOL_FILTERS` goes on the Gateway MCPClient as `tool_filters`. A tool can set `_meta.ui.visibility`; app-only tools (no `"model"`) stay out of the model's tool list but remain callable by the page.
- **Frontend frame**: the chat renders the page in a sandboxed iframe and connects it with the `@modelcontextprotocol/ext-apps` host bridge (`frontend/src/components/chat/McpAppFrame.tsx`). The page gets the tool input, the full tool result, and FAST's theme (`light` or `dark`, from the `dark` class on the root element) and style variables, so a page that uses the MCP Apps style variables matches the chat.

A server declares its page as a resource with MIME type `text/html;profile=mcp-app`.

## Supported patterns

`strands-single-agent` and `agui-strands-agent` wire the shared module the same way: `tool_filters=MODEL_TOOL_FILTERS` on the MCP client, the `McpApps` hook on the agent, and a branch that calls `answer_proxied_request`. The agents stay basic; the logic does not live in them.

`agui-pydantic-agent` does not use the shared module, because Pydantic AI covers the agent side itself: `MCPToolset` keeps app-only tools away from the model, and `AGUIAdapter` sends the `mcp-apps` `ACTIVITY_SNAPSHOT` after a page tool returns (the pattern adds the `toolCallId` the chat uses to place it). The page's requests are answered by `patterns/agui-pydantic-agent/tools/mcp_apps.py` with `MCPToolset.read_resource_for_app` and `call_tool_for_app`, under the same rules as the shared module: only `ui://` pages a tool declares, only tools visible to the app, Gateway `<target>___<name>` names resolved. Unlike the Strands patterns, the model does not get a note that the page was shown.

## Gateway servers

Any MCP server with a page can render it when it is a Gateway MCP server target. The page event carries `serverId` `gateway`, which the page-call route uses to find the MCP client. Add the MCP server as a Gateway MCP server target (a Lambda target cannot carry the page metadata).

## Security

- The iframe is `sandbox="allow-scripts"` without `allow-same-origin`, so the page cannot reach the chat's cookies, storage or tokens. If it navigates its own frame, the frame is replaced with a notice.
- A Content Security Policy is the first element of the page. It allows only the https origins the page declares in `_meta.ui.csp`; everything else, including network access, is off by default.
- The agent answers only `resources/read` of `ui://` pages that a tool of the server declares, and `tools/call` of tools visible to the app. A tool that does not set `_meta.ui.visibility` is visible to pages and can also be called this way, without a model turn; set `visibility: ["model"]` on tools a page must not call. Gateway and Cedar policies still apply to every Gateway call. Behind the Gateway a tool is listed as `<target>___<name>`; the agent maps the page's name to it and refuses ambiguous names. Requests run with the signed-in user's identity (from the token).

## Use it with your tools

```python
@mcp.tool(meta={"ui": {"resourceUri": "ui://my-app/page.html"}})
def my_tool(text: str) -> dict:
    return {"text": text}

@mcp.resource("ui://my-app/page.html", mime_type="text/html;profile=mcp-app")
def my_page() -> str:
    return "<!doctype html><p>Hello</p>"
```

Allow the tools of a Gateway server in `gateway/policies/policy.cedar`. The page is a single HTML file that talks to the chat with JSON-RPC over `postMessage`, usually through the `@modelcontextprotocol/ext-apps` view SDK.

## Example target (optional)

The QR code server is an optional example of such a server. Set the existing option `backend.qr_code_target.enabled: true` in `infra-cdk/config.yaml` to host `gateway/tools/qr_code/` on AgentCore Runtime as a Gateway MCP server target, like `sample-tool-target`. Its `generate_qr` tool makes a QR code from text and shows it; the page's error correction selector calls the app-only `render_qr` tool through the Gateway. The QR code travels in `structuredContent`, so the model only reads a one-line text. Ask the agent: "Make a QR code for https://aws.amazon.com".

The example is available for CDK deployments (`infra-cdk/`) only; `infra-terraform/` has no `backend.qr_code_target` setting. The QR server was written for FAST with the MCP Apps `qr-server` example ([ext-apps](https://github.com/modelcontextprotocol/ext-apps), commit ea3e9d0e624a20bc1c51310292f09d9b8ed17161) as a reference for the tool interface; no source file or page markup from that example is included.

## Limits

- Pages that need `localStorage`, cookies or their own origin do not work in the opaque-origin iframe.
- Page-initiated messages, opening links and `ui/update-model-context` are not supported. Only text content and `structuredContent` of a tool result reach the page.

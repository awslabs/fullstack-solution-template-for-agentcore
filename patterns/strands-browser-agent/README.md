# Strands Browser Agent Pattern

This pattern uses the [Strands Agents](https://github.com/strands-agents/strands-agents) framework to build a single agent with Gateway tool access, Code Interpreter, a web browser (a `browser` tool built on Playwright and the Amazon Bedrock AgentCore Browser), and AgentCore Memory for conversation history. The chat shows an embedded live view of the browser session.

## Features

- **Token-Level Streaming**: True token-by-token streaming via `agent.stream_async()`
- **AgentCore Memory**: Conversation history persisted across requests via `AgentCoreMemorySessionManager`, with optional long-term memory for cross-session fact recall
- **Code Interpreter**: Secure Python execution via `StrandsCodeInterpreterTools`
- **Browser**: Web browsing through the `browser` tool in `browser.py`, which drives the AgentCore Browser with Playwright and streams one live view URL per turn
- **Gateway Integration**: Access Lambda-based tools through AgentCore Gateway (MCP protocol with OAuth2 auth)
- **Secure Identity**: User identity extracted from validated JWT token (`RequestContext`), not from payload

## Architecture

```
User Request
    |
BedrockAgentCoreApp (agent.py)
    |
Strands Agent (Sonnet model via BedrockModel)
    |
    +-- AgentCore Memory (conversation history)
    |     AgentCoreMemorySessionManager
    |
    +-- Code Interpreter
    |     StrandsCodeInterpreterTools (execute_python_securely)
    |
    +-- Gateway MCP Client (streamable HTTP)
          Lambda-based tools via AgentCore Gateway
```

## File Structure

```
patterns/strands-browser-agent/
├── agent.py                # Main entrypoint (BedrockAgentCoreApp)
├── strands_code_interpreter.py   # Strands @tool wrapper for Code Interpreter
├── tools/
│   └── strands_execute_python.py # Strands-specific tool implementation
├── browser.py                    # Browser tool with live view URL streaming
├── requirements.txt              # Pinned dependencies
└── Dockerfile                    # Container build (Python 3.13)
```

## Available Tools

| Tool | Source | Description |
|------|--------|-------------|
| `execute_python_securely` | Code Interpreter | Execute Python code in a secure sandbox |
| `browser` | AgentCore Browser | Browse and interact with web pages |
| Gateway tools | AgentCore Gateway | Lambda-based tools discovered via MCP |

## Model

- **Agent**: `us.anthropic.claude-sonnet-4-5-20250929-v1:0` (Sonnet via Bedrock)

## Streaming Events

The agent yields SSE `data: {json}` lines via `agent.stream_async()`. The frontend parser at `frontend/src/lib/agentcore-client/parsers/strands.ts` handles these event types:

| Event | Format | Description |
|-------|--------|-------------|
| Text | `{"data": "text"}` | Token-level text content |
| Tool use start | `{"current_tool_use": {...}, "delta": {"toolUse": {"input": ""}}}` | Tool invocation begins |
| Tool use delta | `{"current_tool_use": {...}, "delta": {"toolUse": {"input": "..."}}}` | Streaming tool input |
| Tool result | `{"message": {"role": "user", "content": [{"toolResult": {...}}]}}` | Tool execution result |
| Result | `{"result": {"stop_reason": "end_turn"}}` | Agent finished |
| Lifecycle | `{"init_event_loop": true}` / `{"start_event_loop": true}` | Agent lifecycle events |

## Memory Integration

This pattern uses **AgentCore Memory** for conversation persistence and optional long-term recall:

**Short-term memory** (always active):
1. `MEMORY_ID` environment variable provides the memory resource ID
2. `AgentCoreMemoryConfig` is initialized with `memory_id`, `session_id`, and `actor_id` (user ID)
3. `AgentCoreMemorySessionManager` handles storing/retrieving conversation history
4. Memory is tied to the `runtimeSessionId` from the client

**Long-term memory** (opt-in via `use_long_term_memory: true` in `config.yaml`):
1. The CDK stack passes `USE_LONG_TERM_MEMORY=true` to the agent runtime
2. The agent configures a `RetrievalConfig` for the `/facts/{actorId}` namespace
3. AgentCore extracts facts from conversations asynchronously and stores them per user (keyed by Cognito `userId`)
4. On each turn, relevant facts are retrieved and injected into the agent context, enabling cross-session personalization
5. Additional costs apply: $0.75/1,000 records stored + $0.50/1,000 retrieval calls

See [Memory Integration Guide](../../docs/MEMORY_INTEGRATION.md) for full details.

## Security

- **User identity**: Extracted from the validated JWT token via `RequestContext`, not from the payload body
- **STACK_NAME validation**: Validated for alphanumeric format before use in SSM parameter paths
- **Payload validation**: Required fields (`prompt`, `runtimeSessionId`) validated before processing
- **Gateway auth**: OAuth2 client credentials flow via Cognito for machine-to-machine authentication with user identity propagation for Cedar policy evaluation

## Deployment

```bash
cd infra-cdk
# Set pattern in config.yaml:
#   backend:
#     pattern: strands-browser-agent
#     deployment_type: docker  # or zip
cdk deploy
```

Both Docker and ZIP deployment types are supported.

## Dependencies

```
strands-agents==1.24.0
mcp==1.26.0
bedrock-agentcore[strands-agents]==1.2.0
PyJWT[crypto]>=2.10.1
```

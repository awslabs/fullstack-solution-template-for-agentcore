# Stop Streaming

While a reply streams, the chat shows a Stop button in place of Send. Clicking it does two things:

1. The browser aborts the streaming request, so the chat stops reading and the partial reply stays on screen, marked "Response stopped".
2. The browser sends one cancel request to the agent in the same session. AgentCore Runtime does not pass the abort on to the container, so the agent would otherwise keep running. The request is fire and forget: it is not retried and the chat does not wait for it.

The agent looks up the running agent for the user and session and calls `agent.cancel()`. Strands stops at its next safe point (between model chunks, before a tool starts, or after a tool returns) and saves its own last message to memory, so the next message continues from there.

`agui-pydantic-agent` passes a Pydantic AI `CancellationToken` to the run and fires it. The run stops without waiting for the model request in flight to finish, and the stream ends with `RUN_FINISHED`. A stopped turn is not saved to the pattern's conversation store, so the next turn continues from the last completed one; the partial reply stays visible in the chat only.

| Pattern | Stop |
|---|---|
| `strands-single-agent` | Supported |
| `agui-strands-agent` | Supported |
| `agui-pydantic-agent` | Supported |
| `langgraph-single-agent` | UI only: the agent has no cancel handler |
| `claude-agent-sdk-single-agent` | UI only: the agent has no cancel handler |
| `claude-agent-sdk-multi-agent` | UI only: the agent has no cancel handler |
| `agui-langgraph-agent` | UI only: a cancel request would run as a chat turn |

"UI only" means the chat stops reading and shows the reply as stopped, but the agent finishes its turn.

## Limits

- The Stop button is disabled until the first stream event of the turn arrives. A cancel that reaches the agent after its turn ended (late cancel) can stop the next turn of the same session.
- In the Strands patterns, a running tool is not interrupted. The turn stops when the tool returns.
- Patterns other than the two Strands patterns and `agui-pydantic-agent` have no backend cancel. Stop only ends the browser side.
- The saved reply text comes from the client: the cancel request carries the text the chat had on screen, and the agent saves it as the reply. Without it, the agent stops with its default cancel message.

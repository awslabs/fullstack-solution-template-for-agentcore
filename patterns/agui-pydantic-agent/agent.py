"""AG-UI Pydantic AI agent with Gateway MCP tools and Code Interpreter."""

from __future__ import annotations

import json
import logging
import os

from ag_ui.core import (
    ActivitySnapshotEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    ToolCallResultEvent,
)
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from pydantic_ai import Agent, CancellationToken
from pydantic_ai.conversation_store import InMemoryConversationStore
from pydantic_ai.models.bedrock import BedrockConverseModel
from pydantic_ai.providers.bedrock import BedrockProvider
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai.usage import UsageLimits
from tools.gateway import create_gateway_toolset
from tools.mcp_apps import answer_proxied_request
from utils.auth import extract_user_id_from_context

from tools.code_interpreter import PydanticAICodeInterpreterTools

logger = logging.getLogger(__name__)

app = BedrockAgentCoreApp()

SYSTEM_PROMPT = (
    "You are a helpful assistant with access to tools via the Gateway and Code Interpreter. "
    "When asked about your tools, list them and explain what they do."
)

REGION = os.environ.get("AWS_REGION", "us-east-1")
MODEL = BedrockConverseModel(
    "us.anthropic.claude-sonnet-5-5",
    provider=BedrockProvider(region_name=REGION),
)
CODE_INTERPRETER = PydanticAICodeInterpreterTools(REGION).tool

# The chat sends only the new message of each turn, so the history is kept here.
# AgentCore Runtime runs each session in its own microVM, so this in-memory store
# lasts as long as the session. For history that outlives it, pass a durable
# ConversationStore, e.g. PostgresConversationStore from pydantic-ai-harness.
CONVERSATIONS = InMemoryConversationStore()


class _Run:
    """A running agent, stopped through its Pydantic AI `CancellationToken`.

    A stopped turn is not saved to the conversation store, so the shown text a
    cancel request carries is not used here.
    """

    def __init__(self) -> None:
        self.token = CancellationToken()

    def cancel(self, message: object = None) -> None:
        self.token.cancel()


# Runs in flight, by (user, session). utils/run_cancellation.py does the same for
# the Strands patterns but imports Strands, which this container doesn't install.
running: dict[tuple[str, str], _Run] = {}


def cancel_run(user_id: str, session_id: str, message: object = None) -> None:
    """Stop the run of this user and session, if one is in flight."""
    run = running.get((user_id, session_id))
    if run is not None:
        run.cancel(message=message)


def _dump(event) -> dict:
    return event.model_dump(mode="json", by_alias=True, exclude_none=True)


@app.entrypoint
async def invocations(payload: dict, context: RequestContext):
    # build_run_input skips content types the installed ag-ui-protocol doesn't know
    # (with a warning) instead of failing the whole request.
    input_data = AGUIAdapter.build_run_input(json.dumps(payload).encode())
    actor_id = extract_user_id_from_context(context)
    forwarded = input_data.forwarded_props or {}

    # Stop: cancel the run of the same user and session (docs/STOP_STREAMING.md).
    if forwarded.get("action") == "cancel":
        cancel_run(actor_id, input_data.thread_id, forwarded.get("message"))
        yield {"cancelled": True}
        return

    gateway = create_gateway_toolset(actor_id)

    # An MCP Apps page asks to read a page or call a tool: answer without the model.
    proxied = forwarded.get("__proxiedMCPRequest")
    if proxied is not None:
        ids = {"thread_id": input_data.thread_id, "run_id": input_data.run_id}
        yield _dump(RunStartedEvent(**ids))
        result = await answer_proxied_request({"gateway": gateway}, proxied, actor_id)
        yield _dump(RunFinishedEvent(**ids, result=result))
        return

    agent = Agent(
        model=MODEL,
        instructions=SYSTEM_PROMPT,
        tools=[CODE_INTERPRETER],
        toolsets=[gateway.prefixed("gateway")],
    )
    # The store loads the conversation of this threadId before the run and saves the
    # turn after it. The scope keeps one user from reading another's conversation.
    adapter = AGUIAdapter(
        agent=agent,
        run_input=input_data,
        conversation_store=CONVERSATIONS,
        conversation_scope=actor_id,
    )

    run = _Run()
    running[(actor_id, input_data.thread_id)] = run
    last_tool_call_id = None
    try:
        async for event in adapter.run_stream(
            # With a store, usage limits count the whole conversation, not one turn.
            usage_limits=UsageLimits(request_limit=None),
            cancellation_token=run.token,
        ):
            if isinstance(event, ToolCallResultEvent):
                last_tool_call_id = event.tool_call_id
            elif (
                isinstance(event, ActivitySnapshotEvent)
                and event.activity_type == "mcp-apps"
                and isinstance(event.content, dict)
            ):
                # The adapter sends the page right after its tool's result; the chat
                # needs that tool call id to show the page under the call.
                event = event.model_copy(
                    update={
                        "content": {**event.content, "toolCallId": last_tool_call_id}
                    }
                )
            yield _dump(event)
    except Exception as exc:
        logger.exception("Agent run failed")
        yield _dump(
            RunErrorEvent(
                message=str(exc) or type(exc).__name__, code=type(exc).__name__
            )
        )
    finally:
        if running.get((actor_id, input_data.thread_id)) is run:
            running.pop((actor_id, input_data.thread_id), None)


if __name__ == "__main__":
    app.run()

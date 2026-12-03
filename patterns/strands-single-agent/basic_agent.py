"""Strands agent with Gateway MCP tools, Memory, and Code Interpreter."""

import json
import logging
import os

from bedrock_agentcore.memory.integrations.strands.config import (
    AgentCoreMemoryConfig,
    RetrievalConfig,
)
from bedrock_agentcore.memory.integrations.strands.session_manager import (
    AgentCoreMemorySessionManager,
)
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from strands import Agent
from strands.models import BedrockModel
from tools.gateway import create_gateway_mcp_client
from tools.mcp_registry import build_registry_mcp_clients, is_discovery_enabled
from utils.auth import extract_user_id_from_context
from utils.mcp_apps import McpApps, answer_proxied_request
from utils.run_cancellation import cancel_run, running

from tools.code_interpreter import StrandsCodeInterpreterTools

logger = logging.getLogger(__name__)

app = BedrockAgentCoreApp()

SYSTEM_PROMPT = (
    "You are a helpful assistant with access to tools via the Gateway and Code Interpreter. "
    "When asked about your tools, list them and explain what they do."
)


def _create_session_manager(
    user_id: str, session_id: str
) -> AgentCoreMemorySessionManager:
    """Create an AgentCore memory session manager, optionally with long-term semantic retrieval.

    When the USE_LONG_TERM_MEMORY environment variable is "true", configures retrieval
    from the /facts/{actorId} namespace so the agent recalls facts across sessions.
    When false (default), only short-term memory (conversation history) is active,
    avoiding the additional storage and retrieval costs of long-term memory.

    Args:
        user_id: Unique identifier for the user (actor), extracted from the JWT sub claim.
        session_id: Unique identifier for the current conversation session.

    Returns:
        An AgentCoreMemorySessionManager bound to the user and session.
    """
    memory_id = os.environ.get("MEMORY_ID")
    if not memory_id:
        raise ValueError("MEMORY_ID environment variable is required")

    use_ltm = os.environ.get("USE_LONG_TERM_MEMORY", "false").lower() == "true"

    top_k = int(os.environ.get("LTM_TOP_K", "10"))
    relevance_score = float(os.environ.get("LTM_RELEVANCE_SCORE", "0.3"))

    # Only pass retrieval_config when LTM is explicitly enabled.
    # Omitting it means the session manager uses short-term memory only,
    # which avoids the $0.50/1,000 retrieval and $0.75/1,000 storage costs.
    retrieval_config = (
        {
            "/facts/{actorId}": RetrievalConfig(
                top_k=top_k,
                relevance_score=relevance_score,
            )
        }
        if use_ltm
        else None
    )

    config = AgentCoreMemoryConfig(
        memory_id=memory_id,
        session_id=session_id,
        actor_id=user_id,
        retrieval_config=retrieval_config,
    )
    return AgentCoreMemorySessionManager(
        agentcore_memory_config=config,
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
    )


def create_strands_agent(user_id: str, session_id: str) -> tuple[Agent, McpApps]:
    """Create a Strands agent with Gateway tools, memory, and Code Interpreter."""

    bedrock_model = BedrockModel(
        model_id="us.anthropic.claude-sonnet-4-5-20250929-v1:0", temperature=0.1
    )

    session_manager = _create_session_manager(user_id, session_id)

    region = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
    code_tools = StrandsCodeInterpreterTools(region)

    gateway_client = create_gateway_mcp_client(user_id)

    # Base tools: Gateway MCP client + secure Code Interpreter.
    tools: list = [gateway_client, code_tools.execute_python_securely]

    # Auto-connect MCP servers discovered from the AWS Agent Registry (opt-in via
    # MCP_REGISTRY_DISCOVERY_ENABLED). Each discovered public streamable-HTTP
    # server becomes a live MCPClient tool provider on the agent. Fail-soft: any
    # discovery/config error yields zero extra clients and the agent still runs
    # on its built-in and gateway tools. (Misconfiguration is caught loudly at
    # deploy time by the CDK config-manager / Terraform variable validation, so
    # this runtime guard is defense-in-depth, not the primary check.)
    if is_discovery_enabled():
        try:
            tools.extend(build_registry_mcp_clients())
        except Exception:
            logger.exception(
                "[MCP-REGISTRY] Registry discovery failed; continuing without registry tools"
            )

    # MCP Apps: shows the pages of Gateway tools that have one (utils/mcp_apps.py).
    apps = McpApps({"gateway": gateway_client})
    agent = Agent(
        name="strands_agent",
        system_prompt=SYSTEM_PROMPT,
        tools=tools,
        model=bedrock_model,
        session_manager=session_manager,
        hooks=[apps],
        trace_attributes={"user.id": user_id, "session.id": session_id},
    )
    return agent, apps


@app.entrypoint
async def invocations(payload, context: RequestContext):
    """Main entrypoint — called by AgentCore Runtime on each request.

    Extracts user ID from the validated JWT token (not the payload body)
    to prevent impersonation via prompt injection.
    """
    user_query = payload.get("prompt")
    session_id = payload.get("runtimeSessionId")

    if payload.get("action") == "cancel":
        cancel_run(
            extract_user_id_from_context(context), session_id, payload.get("message")
        )
        yield {"cancelled": True}
        return

    # An MCP Apps page asks to read a page or call a tool: answer without the model.
    if payload.get("action") == "mcp_proxy":
        user_id = extract_user_id_from_context(context)
        gateway_client = create_gateway_mcp_client(user_id)
        with gateway_client:
            result = await answer_proxied_request(
                {"gateway": gateway_client}, payload.get("request"), user_id
            )
        yield {"mcpResult": result}
        return

    if not all([user_query, session_id]):
        yield {
            "status": "error",
            "error": "Missing required fields: prompt or runtimeSessionId",
        }
        return

    user_id = None
    try:
        user_id = extract_user_id_from_context(context)
        agent, apps = create_strands_agent(user_id, session_id)
        running[(user_id, session_id)] = agent

        async for event in agent.stream_async(user_query):
            yield json.loads(json.dumps(dict(event), default=str))
            for page in apps.pop_pages():
                yield {"mcpApp": page}

    except Exception as e:
        logger.exception("Agent run failed")
        yield {"status": "error", "error": str(e)}
    finally:
        running.pop((user_id, session_id), None)


if __name__ == "__main__":
    app.run()

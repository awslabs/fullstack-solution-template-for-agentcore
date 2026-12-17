// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type {
  AgentCoreConfig,
  AgentPattern,
  ChunkParser,
  McpProxyRequest,
  StreamCallback,
} from "./types"
import { parseStrandsChunk } from "./parsers/strands"
import { parseLanggraphChunk } from "./parsers/langgraph"
import { parseClaudeAgentSdkChunk } from "./parsers/claude-agent-sdk"
import { parseAguiChunk } from "./parsers/agui"
import { readSSEStream } from "./utils/sse"

/** Resolve parser from pattern prefix. Defaults to strands parser. */
function getParser(pattern: AgentPattern): ChunkParser {
  if (pattern.startsWith("agui-")) return parseAguiChunk
  if (pattern.startsWith("langgraph-")) return parseLanggraphChunk
  if (pattern.startsWith("claude-")) return parseClaudeAgentSdkChunk
  if (pattern.startsWith("strands-")) return parseStrandsChunk
  return parseStrandsChunk
}

// Patterns whose agent handles a cancel request; others would read it as a chat message
const CANCEL_PATTERNS = ["strands-single-agent", "agui-strands-agent", "agui-pydantic-agent"]

export class AgentCoreClient {
  private runtimeArn: string
  private region: string
  private pattern: AgentPattern
  private parser: ChunkParser

  constructor(config: AgentCoreConfig) {
    this.runtimeArn = config.runtimeArn
    this.region = config.region ?? "us-east-1"
    this.pattern = config.pattern
    this.parser = getParser(config.pattern)
  }

  generateSessionId(): string {
    return crypto.randomUUID()
  }

  async invoke(
    query: string,
    sessionId: string,
    accessToken: string,
    signal: AbortSignal | undefined,
    onEvent: StreamCallback
  ): Promise<void> {
    if (!accessToken) throw new Error("No valid access token found.")
    if (!this.runtimeArn) throw new Error("Agent Runtime ARN not configured.")

    // Build payload based on pattern — AG-UI protocol expects a different format
    const body = this.pattern.startsWith("agui-")
      ? {
          threadId: sessionId,
          runId: crypto.randomUUID(),
          messages: [{ id: crypto.randomUUID(), role: "user", content: query }],
          state: {},
          tools: [],
          context: [],
          forwardedProps: {},
        }
      : {
          prompt: query,
          runtimeSessionId: sessionId,
        }

    const response = await this.post(body, sessionId, accessToken, signal)

    if (!response.ok) {
      const errorText = await response.text()
      throw new Error(`HTTP ${response.status}: ${errorText}`)
    }

    await readSSEStream(response, this.parser, onEvent)
  }

  // Ask the agent to stop the reply in flight. Fire and forget.
  cancel(sessionId: string, accessToken: string, shownText?: string): void {
    if (!CANCEL_PATTERNS.includes(this.pattern)) return
    // The agent saves this text as the reply, so history matches what the user saw
    const message = shownText || undefined
    const body = this.pattern.startsWith("agui-")
      ? {
          threadId: sessionId,
          runId: crypto.randomUUID(),
          messages: [],
          state: {},
          tools: [],
          context: [],
          forwardedProps: { action: "cancel", message },
        }
      : { runtimeSessionId: sessionId, action: "cancel", message }
    this.post(body, sessionId, accessToken).catch(() => {})
  }

  private post(
    body: unknown,
    sessionId: string,
    accessToken: string,
    signal?: AbortSignal
  ): Promise<Response> {
    const endpoint = `https://bedrock-agentcore.${this.region}.amazonaws.com`
    const escapedArn = encodeURIComponent(this.runtimeArn)
    const url = `${endpoint}/runtimes/${escapedArn}/invocations?qualifier=DEFAULT`

    const traceId = `1-${Math.floor(Date.now() / 1000).toString(16)}-${crypto.randomUUID()}`

    // User identity is extracted server-side from the validated JWT token
    // (Authorization header), not sent in the payload body. This prevents
    // impersonation via prompt injection.
    return fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "X-Amzn-Trace-Id": traceId,
        "Content-Type": "application/json",
        "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": sessionId,
      },
      body: JSON.stringify(body),
      signal,
    })
  }

  /**
   * Ask the agent to run one MCP request for an MCP Apps page. The agent answers
   * without calling the model; the MCP result is in the response.
   */
  async proxyMcpRequest(
    request: McpProxyRequest,
    sessionId: string,
    accessToken: string
  ): Promise<unknown> {
    if (!accessToken) throw new Error("No valid access token found.")
    if (!this.runtimeArn) throw new Error("Agent Runtime ARN not configured.")

    const body = this.pattern.startsWith("agui-")
      ? {
          threadId: sessionId,
          runId: crypto.randomUUID(),
          messages: [],
          state: {},
          tools: [],
          context: [],
          forwardedProps: { __proxiedMCPRequest: request },
        }
      : { runtimeSessionId: sessionId, action: "mcp_proxy", request }
    const response = await this.post(body, sessionId, accessToken)
    if (!response.ok) throw new Error(`HTTP ${response.status}: ${await response.text()}`)
    return parseProxyResponse(await response.text())
  }
}

/** The MCP result in the SSE text of a proxied request: AG-UI RUN_FINISHED or Strands `mcpResult`. */
export function parseProxyResponse(text: string): unknown {
  for (const line of text.split("\n")) {
    if (!line.startsWith("data: ")) continue
    let event: { type?: string; result?: unknown; mcpResult?: unknown; message?: string }
    try {
      event = JSON.parse(line.substring(6))
    } catch {
      continue
    }
    if (event.type === "RUN_ERROR") throw new Error(event.message ?? "MCP request failed")
    const result = event.type === "RUN_FINISHED" ? event.result : event.mcpResult
    if (result === undefined) continue
    const error = (result as { error?: unknown } | null)?.error
    if (typeof error === "string") throw new Error(error)
    return result
  }
  throw new Error("The agent did not answer the MCP request.")
}

// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

/** Supported agent pattern prefixes — determines the frontend parser */
export type AgentPattern =
  `agui-${string}` | `strands-${string}` | `langgraph-${string}` | `claude-${string}`

/** Configuration for AgentCoreClient */
export interface AgentCoreConfig {
  runtimeArn: string
  region?: string
  pattern: AgentPattern
}

/** The content of an `mcp-apps` page; the page itself is read with `resources/read`. */
export interface UiResource {
  resourceUri: string
  serverId: string
  toolInput: Record<string, unknown>
  result: Record<string, unknown>
}

/** A request from a page for the agent to run against the MCP server. */
export interface McpProxyRequest {
  serverId: string
  method: "resources/read" | "tools/call"
  params?: Record<string, unknown>
}

/** Stream event types emitted by parsers */
export type StreamEvent =
  | { type: "text"; content: string }
  | { type: "tool_use_start"; toolUseId: string; name: string }
  | { type: "tool_use_delta"; toolUseId: string; input: string }
  | { type: "tool_stream"; toolUseId: string; data: unknown }
  | { type: "tool_result"; toolUseId: string; result: string }
  | { type: "ui_resource"; toolUseId: string; ui: UiResource }
  | { type: "message"; role: string; content: unknown[] }
  | { type: "result"; stopReason: string }
  | { type: "lifecycle"; event: string }

/** Callback invoked with each stream event */
export type StreamCallback = (event: StreamEvent) => void

/** Parses a single SSE line and emits events via callback */
export type ChunkParser = (line: string, callback: StreamCallback) => void

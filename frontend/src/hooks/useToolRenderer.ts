import type { ReactNode } from "react"
import type { ToolCallStatus } from "@/components/chat/types"
import type { McpProxyRequest, UiResource } from "@/lib/agentcore-client/types"

export interface ToolRenderProps {
  name: string
  args: string
  status: ToolCallStatus
  result?: string
  /** MCP Apps page to render under the tool call, when the tool declares one. */
  ui?: UiResource
  /** Runs an MCP request for the page through the agent. */
  onAppProxy?: (request: McpProxyRequest) => Promise<unknown>
}

export type ToolRenderFn = (props: ToolRenderProps) => ReactNode

const renderers = new Map<string, ToolRenderFn>()

export function useDefaultTool(render: ToolRenderFn) {
  renderers.set("*", render)
}

export function useToolRenderer(name: string, render: ToolRenderFn) {
  renderers.set(name, render)
}

export function getToolRenderer(name: string): ToolRenderFn | null {
  return renderers.get(name) ?? renderers.get("*") ?? null
}

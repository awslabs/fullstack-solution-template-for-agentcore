// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { describe, it, expect, vi, afterEach } from "vitest"
import { act, cleanup, render, waitFor } from "@testing-library/react"
import { McpAppFrame } from "@/components/chat/McpAppFrame"
import type { McpProxyRequest, UiResource } from "@/lib/agentcore-client/types"

const ui: UiResource = {
  resourceUri: "ui://example/page.html",
  serverId: "gateway",
  toolInput: {},
  result: { content: [{ type: "text", text: "done" }] },
}
const page = { contents: [{ text: "<p>view</p>" }] }

type Msg = {
  jsonrpc: string
  id?: number
  method?: string
  params?: Record<string, unknown>
  result?: { hostContext: { theme: string; styles: { variables: object } } }
  error?: unknown
}

async function setup(onProxy: (r: McpProxyRequest) => Promise<unknown>) {
  const proxy = vi.fn(onProxy)
  const view = render(<McpAppFrame ui={ui} toolName="example_tool" onProxy={proxy} />)
  await waitFor(() => expect(view.container.querySelector("iframe")).not.toBeNull())
  const iframe = view.container.querySelector("iframe") as HTMLIFrameElement
  const win = iframe.contentWindow as Window
  const toView: Msg[] = []
  vi.spyOn(win, "postMessage").mockImplementation(((m: Msg) => void toView.push(m)) as never)
  const fromView = (id: number, method: string, params: unknown) =>
    act(async () => {
      window.dispatchEvent(
        new MessageEvent("message", { data: { jsonrpc: "2.0", id, method, params }, source: win })
      )
    })
  await waitFor(() => expect(iframe.srcdoc).not.toBe(""))
  await fromView(1, "ui/initialize", {
    appInfo: { name: "view", version: "1" },
    appCapabilities: {},
    protocolVersion: "2026-01-26",
  })
  await waitFor(() => expect(toView.some(m => m.id === 1)).toBe(true))
  const request = async (id: number, method: string, params: unknown) => {
    await fromView(id, method, params)
    await waitFor(() => expect(toView.some(m => m.id === id)).toBe(true))
    return toView.find(m => m.id === id) as Msg
  }
  return { iframe, proxy, toView, request }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  document.documentElement.classList.remove("dark")
})

describe("McpAppFrame", () => {
  it("reads the page through the agent in a sandbox without same-origin access", async () => {
    const { iframe, proxy } = await setup(async () => page)
    expect(proxy).toHaveBeenCalledWith({
      serverId: "gateway",
      method: "resources/read",
      params: { uri: ui.resourceUri },
    })
    expect(iframe.getAttribute("sandbox")).toBe("allow-scripts")
    expect(iframe.srcdoc).toContain("<p>view</p>")
  })

  it("forwards page requests to the agent and returns refusals as errors", async () => {
    const { proxy, request } = await setup(async r => {
      if (r.method === "resources/read" && r.params?.uri === ui.resourceUri) return page
      if (r.method === "tools/call" && r.params?.name === "example_action") return { content: [] }
      throw new Error("refused")
    })
    expect(
      (await request(2, "tools/call", { name: "example_action", arguments: {} })).result
    ).toBeDefined()
    expect(proxy).toHaveBeenCalledWith(expect.objectContaining({ method: "tools/call" }))
    expect((await request(3, "tools/call", { name: "other" })).error).toBeDefined()
  })

  it("sends FAST's theme and style variables to the page", async () => {
    document.documentElement.classList.add("dark")
    const { toView } = await setup(async () => page)
    const init = toView.find(m => m.id === 1)
    expect(init?.result.hostContext.theme).toBe("dark")
    expect(init?.result.hostContext.styles.variables).toHaveProperty("--color-background-primary")
  })
})

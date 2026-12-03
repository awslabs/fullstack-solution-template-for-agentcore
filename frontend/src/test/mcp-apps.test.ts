// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { describe, it, expect } from "vitest"
import { buildCsp, buildSrcdoc, parsePage } from "@/lib/mcp-apps"
import { parseProxyResponse } from "@/lib/agentcore-client/client"
import { parseAguiChunk } from "@/lib/agentcore-client/parsers/agui"
import { parseStrandsChunk } from "@/lib/agentcore-client/parsers/strands"
import type { StreamEvent } from "@/lib/agentcore-client/types"

describe("MCP Apps", () => {
  it("drops malformed origins from the CSP", () => {
    const csp = buildCsp({
      connectDomains: [
        "https://api.example.com",
        "*",
        "http://x.com",
        "https://a.com; script-src *",
      ],
    })
    expect(csp).toContain("connect-src https://api.example.com;")
    expect(csp).not.toMatch(/\*(?!\.)|http:|a\.com/)
  })

  it("puts the CSP before the page and reads text or blob pages", () => {
    const html = parsePage({ contents: [{ blob: btoa("<p>x</p>") }] }).html
    expect(html).toBe("<p>x</p>")
    expect(buildSrcdoc({ html })).toMatch(
      /^<!doctype html><meta http-equiv="Content-Security-Policy"/
    )
    expect(() => parsePage({ contents: [] })).toThrow()
  })

  it("reads the proxy answer of both patterns and throws the agent's error", () => {
    const agui = (result: unknown) => `data: ${JSON.stringify({ type: "RUN_FINISHED", result })}\n`
    const strands = (mcpResult: unknown) => `data: ${JSON.stringify({ mcpResult })}\n`
    for (const answer of [agui, strands]) {
      expect(parseProxyResponse(answer({ ok: 1 }))).toEqual({ ok: 1 })
      expect(() => parseProxyResponse(answer({ error: "Unknown tool" }))).toThrow("Unknown tool")
    }
  })

  it("parses an mcp-apps snapshot and ignores malformed ones", () => {
    const events: StreamEvent[] = []
    const content = { resourceUri: "ui://a", serverId: "gateway", toolCallId: "t1", result: {} }
    const snap = (c: unknown) =>
      `data: ${JSON.stringify({ type: "ACTIVITY_SNAPSHOT", activityType: "mcp-apps", content: c })}`
    parseAguiChunk(snap(content), e => events.push(e))
    parseAguiChunk(snap({ ...content, serverId: 1 }), e => events.push(e))
    expect(events).toHaveLength(1)
    expect(events[0]).toMatchObject({ type: "ui_resource", toolUseId: "t1" })
  })

  it("parses the page event of a Strands agent", () => {
    const events: StreamEvent[] = []
    const mcpApp = { resourceUri: "ui://a", serverId: "gateway", toolCallId: "t1", result: {} }
    parseStrandsChunk(`data: ${JSON.stringify({ mcpApp })}`, e => events.push(e))
    expect(events).toMatchObject([{ type: "ui_resource", toolUseId: "t1" }])
  })
})

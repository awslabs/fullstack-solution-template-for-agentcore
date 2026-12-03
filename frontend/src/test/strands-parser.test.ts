import { describe, it, expect } from "vitest"
import { parseStrandsChunk } from "@/lib/agentcore-client/parsers/strands"

describe("parseStrandsChunk", () => {
  it("emits tool_stream for a tool stream event", () => {
    const events: unknown[] = []
    const line = `data: ${JSON.stringify({
      type: "tool_stream",
      data: "ignored",
      tool_stream_event: { tool_use: { toolUseId: "t1" }, data: { live_view_url: "https://x" } },
    })}`
    parseStrandsChunk(line, e => events.push(e))
    expect(events).toEqual([
      { type: "tool_stream", toolUseId: "t1", data: { live_view_url: "https://x" } },
    ])
  })
})

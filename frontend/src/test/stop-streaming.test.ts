// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { describe, it, expect, vi } from "vitest"
import { AgentCoreClient } from "@/lib/agentcore-client"

describe("Stop: cancel request", () => {
  it("sends a cancel to the patterns with a cancel handler only", () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response())
    vi.stubGlobal("fetch", fetchMock)

    for (const pattern of [
      "strands-single-agent",
      "agui-strands-agent",
      "agui-pydantic-agent",
      "langgraph-single-agent",
    ]) {
      new AgentCoreClient({ runtimeArn: "arn", region: "us-east-1", pattern }).cancel(
        "s1",
        "t",
        "shown"
      )
    }

    const bodies = fetchMock.mock.calls.map(([, init]) => JSON.parse(init.body))
    expect(bodies).toHaveLength(3)
    expect(bodies[0]).toMatchObject({
      runtimeSessionId: "s1",
      action: "cancel",
      message: "shown",
    })
    expect(bodies[1].forwardedProps).toEqual({ action: "cancel", message: "shown" })
    expect(bodies[2].forwardedProps).toEqual({ action: "cancel", message: "shown" })
  })
})

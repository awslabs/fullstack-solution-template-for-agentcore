// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import * as cdk from "aws-cdk-lib"
import { Template } from "aws-cdk-lib/assertions"
import { FastMainStack } from "../lib/fast-main-stack"
import { ConfigManager } from "../lib/utils/config-manager"

// The example target (backend.qr_code_target) adds a Runtime and a Gateway MCP server target when enabled.
function synth(enabled: boolean): Template {
  const props = new ConfigManager("config.yaml").getProps()
  props.backend.qr_code_target = { enabled }
  const app = new cdk.App({ context: { "aws:cdk:bundling-stacks": [] } })
  const stack = new FastMainStack(app, "qr-code-test", {
    config: props,
    env: { account: "111111111111", region: "us-east-1" },
  })
  return Template.fromStack(stack)
}

const mcpTargets = (template: Template) =>
  Object.values(template.findResources("AWS::BedrockAgentCore::GatewayTarget")).filter(
    r => r.Properties.TargetConfiguration?.Mcp?.McpServer !== undefined
  )

describe("QR code example target", () => {
  test("is added only when enabled", () => {
    expect(mcpTargets(synth(false))).toHaveLength(0)
    const template = synth(true)
    template.resourceCountIs("AWS::BedrockAgentCore::Runtime", 2)
    expect(mcpTargets(template)).toHaveLength(1)
  })
})

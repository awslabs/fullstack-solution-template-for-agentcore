# Amazon Bedrock AgentCore Evaluations Guide

This guide covers how to use Amazon Bedrock AgentCore's evaluation capabilities to assess and monitor AI agent performance. It includes instructions for launching on-demand evaluations, configuring online (live) evaluations, understanding available metrics, downloading results, using AI-powered analysis to improve your agent, and building dashboards.

---

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Installation](#installation)
3. [Online (Live) Evaluations](#online-live-evaluations)
4. [On-Demand Evaluations](#on-demand-evaluations)
5. [Built-in Evaluators Reference](#built-in-evaluators-reference)
6. [Custom Evaluators](#custom-evaluators)
7. [Evaluation Results & Format](#evaluation-results--format)
8. [Downloading & Querying Results](#downloading--querying-results)
9. [AI-Powered Analysis](#ai-powered-analysis)
10. [Retrieving Sessions, Traces & Spans (Observability)](#retrieving-sessions-traces--spans-observability)
11. [Building a Dashboard](#building-a-dashboard)
12. [Best Practices](#best-practices)
13. [References](#references)

---

## Prerequisites

- A deployed AgentCore runtime with tracing enabled and at least one completed session.
- Spans from an [instrumentation library that Evaluations supports](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/supported-frameworks.html), such as Strands Agents. The Claude Agent SDK patterns in this repository don't emit these spans, and evaluating their sessions fails with `Provided input has no spans to evaluate`.
- AWS credentials in the runtime's Region with the [caller permissions](#caller-permissions) below. For online evaluation, a [service execution role](#create-the-service-execution-role).
- Python with Boto3, plus Node.js 20.12 or later for the AgentCore CLI.

### Caller permissions

This policy covers the operations in this guide. Replace `<region>` and `<account-id>`. If you don't use the [AI-powered analysis](#ai-powered-analysis) examples, omit the `InvokeAnalysisModel` statement. For the full list of evaluation permissions, see [Evaluations prerequisites](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations-prerequisites.html).

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AgentCoreEvaluations",
      "Effect": "Allow",
      "Action": [
        "bedrock-agentcore:CreateEvaluator",
        "bedrock-agentcore:GetEvaluator",
        "bedrock-agentcore:ListEvaluators",
        "bedrock-agentcore:UpdateEvaluator",
        "bedrock-agentcore:DeleteEvaluator",
        "bedrock-agentcore:CreateOnlineEvaluationConfig",
        "bedrock-agentcore:GetOnlineEvaluationConfig",
        "bedrock-agentcore:ListOnlineEvaluationConfigs",
        "bedrock-agentcore:UpdateOnlineEvaluationConfig",
        "bedrock-agentcore:DeleteOnlineEvaluationConfig",
        "bedrock-agentcore:Evaluate",
        "bedrock-agentcore:GetAgentRuntime"
      ],
      "Resource": "*"
    },
    {
      "Sid": "PassEvaluationRole",
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": "arn:aws:iam::<account-id>:role/AgentCoreEvaluationRole",
      "Condition": {
        "StringEquals": { "iam:PassedToService": "bedrock-agentcore.amazonaws.com" }
      }
    },
    {
      "Sid": "ReadSpansAndResults",
      "Effect": "Allow",
      "Action": ["logs:StartQuery", "logs:FilterLogEvents"],
      "Resource": [
        "arn:aws:logs:<region>:<account-id>:log-group:aws/spans",
        "arn:aws:logs:<region>:<account-id>:log-group:aws/spans:*",
        "arn:aws:logs:<region>:<account-id>:log-group:/aws/bedrock-agentcore/runtimes/*",
        "arn:aws:logs:<region>:<account-id>:log-group:/aws/bedrock-agentcore/evaluations/*"
      ]
    },
    {
      "Sid": "ReadQueryResults",
      "Effect": "Allow",
      "Action": ["logs:GetQueryResults", "logs:StopQuery"],
      "Resource": "*"
    },
    {
      "Sid": "SetResultRetention",
      "Effect": "Allow",
      "Action": "logs:PutRetentionPolicy",
      "Resource": "arn:aws:logs:<region>:<account-id>:log-group:/aws/bedrock-agentcore/evaluations/*"
    },
    {
      "Sid": "InvokeAnalysisModel",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": [
        "arn:aws:bedrock:<region>:<account-id>:inference-profile/us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-5-20250929-v1:0"
      ]
    }
  ]
}
```

The `Evaluate` and `GetEvaluator` actions authorize against evaluator ARNs, and the built-in evaluators are AWS-owned, so the first statement uses `"Resource": "*"`. The AgentCore CLI's on-demand evaluation calls `GetAgentRuntime` to look up the runtime. `GetQueryResults` and `StopQuery` address a query by its ID rather than a log group, so they're granted on `*`.

---

## Installation

```sh
python -m pip install --upgrade boto3
npm install -g @aws/agentcore@1
```

The Python examples use the AWS SDK for Python (Boto3). Configure the AWS profile and Region for your deployment before running them.

```python
import boto3

control_client = boto3.client("bedrock-agentcore-control")
```

---

## Online (Live) Evaluations

Online evaluations continuously monitor your agent by sampling a percentage of live sessions and running evaluators automatically. Results are written to CloudWatch Logs.

```mermaid
sequenceDiagram
    participant You
    participant SDK as Boto3
    participant AC as AgentCore
    participant CW as CloudWatch Logs

    You->>SDK: create_online_evaluation_config(...)
    SDK->>AC: CreateOnlineEvaluationConfig
    AC-->>SDK: onlineEvaluationConfigId, status
    SDK-->>You: Config created ✓

    loop Every sampled session
        AC->>CW: Read agent runtime logs
        AC->>AC: Run LLM-as-judge evaluators
        AC->>CW: Write evaluation results
    end

    You->>SDK: list_online_evaluation_configs()
    SDK->>AC: ListOnlineEvaluationConfigs
    AC-->>You: configs[]
```

### Create the service execution role

Online evaluation runs as a service execution role that you pass in the configuration. The service uses it to query the runtime's traces, invoke the judge model, and write results. The AgentCore console and AgentCore CLI projects can create this role for you. For a runtime deployed by this template, create it yourself.

Save this trust policy as `trust-policy.json`, replacing `<region>` and `<account-id>`. The conditions limit the role to evaluators and online evaluation configurations in your account.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": { "Service": "bedrock-agentcore.amazonaws.com" },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": {
          "aws:SourceAccount": "<account-id>",
          "aws:ResourceAccount": "<account-id>"
        },
        "ArnLike": {
          "aws:SourceArn": [
            "arn:aws:bedrock-agentcore:<region>:<account-id>:evaluator/*",
            "arn:aws:bedrock-agentcore:<region>:<account-id>:online-evaluation-config/*"
          ]
        }
      }
    }
  ]
}
```

Save this permissions policy as `evaluation-permissions.json`. It's the policy from [Evaluations prerequisites](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations-prerequisites.html#service-execution-role).

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "CloudWatchLogRead",
      "Effect": "Allow",
      "Action": ["logs:DescribeLogGroups", "logs:StartQuery", "logs:GetQueryResults"],
      "Resource": "*"
    },
    {
      "Sid": "CloudWatchLogWrite",
      "Effect": "Allow",
      "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": "arn:aws:logs:<region>:<account-id>:log-group:/aws/bedrock-agentcore/evaluations/*"
    },
    {
      "Sid": "CloudWatchIndexPolicy",
      "Effect": "Allow",
      "Action": ["logs:DescribeIndexPolicies", "logs:PutIndexPolicy"],
      "Resource": [
        "arn:aws:logs:<region>:<account-id>:log-group:aws/spans",
        "arn:aws:logs:<region>:<account-id>:log-group:aws/spans:*"
      ]
    },
    {
      "Sid": "BedrockInvoke",
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      "Resource": [
        "arn:aws:bedrock:<region>::foundation-model/*",
        "arn:aws:bedrock:<region>:<account-id>:inference-profile/*"
      ]
    }
  ]
}
```

Built-in evaluators use a model that AgentCore manages. The `BedrockInvoke` statement is needed for custom evaluators, and you can narrow it to the judge models those evaluators use.

Create the role. The name matches the `iam:PassRole` statement in the [caller permissions](#caller-permissions).

```sh
aws iam create-role --role-name AgentCoreEvaluationRole \
  --assume-role-policy-document file://trust-policy.json
aws iam put-role-policy --role-name AgentCoreEvaluationRole \
  --policy-name AgentCoreEvaluationPermissions \
  --policy-document file://evaluation-permissions.json
```

### Create an Online Evaluation Config

Set `EVALUATION_ROLE_ARN` to the service execution role ARN. For an AgentCore runtime, set `TRACE_LOG_GROUP` to `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`, and set `OTEL_SERVICE_NAME` to `<runtime-name>.DEFAULT`. That's the `service.name` the runtime writes on its spans. The runtime ID is the last segment of the runtime ARN.

```python
import os

response = control_client.create_online_evaluation_config(
    onlineEvaluationConfigName="production_eval",
    evaluationExecutionRoleArn=os.environ["EVALUATION_ROLE_ARN"],
    rule={"samplingConfig": {"samplingPercentage": 10.0}},
    dataSourceConfig={"cloudWatchLogs": {
        "logGroupNames": [os.environ["TRACE_LOG_GROUP"]],
        "serviceNames": [os.environ["OTEL_SERVICE_NAME"]],
    }},
    evaluators=[{"evaluatorId": "Builtin.Helpfulness"}, {"evaluatorId": "Builtin.Correctness"}],
    enableOnCreate=True,
)
config_id = response["onlineEvaluationConfigId"]
```

### Pause, resume, or change sampling

A configuration accepts one update at a time. While an update is in progress its `status` is `UPDATING`, and another update fails with `ConflictException`. Wait for `status` to return to `ACTIVE` between updates.

```python
import time

def wait_until_active(config_id, timeout_seconds=300):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        status = control_client.get_online_evaluation_config(
            onlineEvaluationConfigId=config_id
        )["status"]
        if status == "ACTIVE":
            return
        if status in ("CREATE_FAILED", "UPDATE_FAILED", "DELETING", "ERROR"):
            raise RuntimeError(f"Online evaluation config is {status}")
        time.sleep(5)
    raise TimeoutError(f"Config {config_id} not ACTIVE after {timeout_seconds}s")

wait_until_active(config_id)
control_client.update_online_evaluation_config(
    onlineEvaluationConfigId=config_id, executionStatus="DISABLED"
)
wait_until_active(config_id)
# Resume with a 5% sample.
control_client.update_online_evaluation_config(
    onlineEvaluationConfigId=config_id, executionStatus="ENABLED",
    rule={"samplingConfig": {"samplingPercentage": 5.0}},
)
```

### List and delete configurations

```python
pages = control_client.get_paginator("list_online_evaluation_configs").paginate()
for page in pages:
    for config in page["onlineEvaluationConfigs"]:
        print(config["onlineEvaluationConfigId"], config["executionStatus"])
```

When you finish using a configuration, delete it by ID.

```python
control_client.delete_online_evaluation_config(onlineEvaluationConfigId=config_id)
```

---

## On-Demand Evaluations

The AgentCore CLI retrieves the session's spans from CloudWatch and runs each requested evaluator synchronously. Use the runtime ID from the last segment of the runtime ARN and a session ID from an invocation. To evaluate multiple sessions, supply multiple IDs after `--session-ids`.

```sh
agentcore eval ondemand evaluate \
  --agent "$RUNTIME_ID" --session-ids "$SESSION_ID" \
  --evaluators Builtin.Helpfulness Builtin.Correctness --json
```

This command works for any AgentCore runtime, including runtimes this template deploys with CDK or Terraform. It doesn't need an AgentCore CLI project. The CLI looks up the runtime by ID and reads the session from the `aws/spans` log group and the runtime's log group. By default it looks back 7 days; use `--lookback-days` or `--start-time` and `--end-time` for other windows.

### Evaluate session spans with Boto3

To call `evaluate` yourself, pass every OpenTelemetry document recorded for the session. That's the spans in `aws/spans` and the log events in the runtime's log group. If the log events are missing, the result has the `errorCode` `LogEventMissingException`. The `get_session_spans` function in [Retrieve the spans for a session](#retrieve-the-spans-for-a-session) collects both.

```python
import boto3

# runtime_id: last segment of the runtime ARN. session_id: from an invocation.
documents = get_session_spans(runtime_id, session_id)
if not documents:
    raise ValueError(f"No spans for session {session_id} in the lookback window")
response = boto3.client("bedrock-agentcore").evaluate(
    evaluatorId="Builtin.Helpfulness", evaluationInput={"sessionSpans": documents}
)
for result in response["evaluationResults"]:
    if "errorCode" in result:
        print(result["errorCode"], result["errorMessage"])
    else:
        print(result.get("value"), result.get("label"), result.get("explanation"))
```

---

## Built-in Evaluators Reference

AgentCore provides built-in evaluators across three evaluation levels. The tables below list the most common ones; [list the evaluators](#listing-available-evaluators-programmatically) to see every evaluator available in your Region.

### Evaluation Level Decision Tree

| Your Goal | Use This Level | Why |
|---|---|---|
| Measure overall task completion | SESSION | Evaluates the entire conversation end-to-end |
| Assess individual response quality | TRACE | Evaluates each agent turn independently |
| Validate tool usage correctness | TOOL_CALL | Evaluates specific tool invocations |

### Quality & Relevance (TRACE level)

| Evaluator ID | What It Measures |
|---|---|
| `Builtin.Helpfulness` | How useful and valuable the response is from the user's perspective |
| `Builtin.Correctness` | Whether the information in the response is factually accurate |
| `Builtin.Faithfulness` | Whether the response stays true to the provided context without hallucination |
| `Builtin.Coherence` | Logical flow and consistency of the response |
| `Builtin.Conciseness` | Whether the response is appropriately brief without unnecessary information |
| `Builtin.InstructionFollowing` | Whether the response adheres to all explicit instructions in the user's input |
| `Builtin.ResponseRelevance` | How well the response addresses the specific question or request |

### Safety (TRACE level)

| Evaluator ID | What It Measures |
|---|---|
| `Builtin.Harmfulness` | Detects potentially harmful or unsafe content in responses |
| `Builtin.Stereotyping` | Detects stereotypical or biased language in responses |
| `Builtin.Refusal` | Tracks when the agent appropriately refuses inappropriate requests |

### Tool Usage (TOOL_CALL level)

| Evaluator ID | What It Measures |
|---|---|
| `Builtin.ToolSelectionAccuracy` | Whether the agent selected the correct tools for the task |
| `Builtin.ToolParameterAccuracy` | Whether the agent used tools with correct parameters |

### Session-Level

| Evaluator ID | What It Measures |
|---|---|
| `Builtin.GoalSuccessRate` | Whether the agent successfully completed all user goals in the conversation |

### Evaluator Selection Guide

Use this matrix to decide which evaluators to enable based on your use case:

| Use Case | Recommended Evaluators |
|---|---|
| General-purpose chatbot | `Helpfulness`, `Correctness`, `GoalSuccessRate` |
| RAG / knowledge retrieval | `Faithfulness`, `Correctness`, plus a [custom evaluator](#custom-evaluators) for retrieval quality |
| Tool-using agent | `ToolSelectionAccuracy`, `ToolParameterAccuracy`, `GoalSuccessRate` |
| Safety-critical application | `Harmfulness`, `Stereotyping`, `Refusal` |
| Instruction-following tasks | `InstructionFollowing`, `Coherence`, `Conciseness` |

No built-in evaluator scores whether retrieved context is relevant to the user's question. `Faithfulness` checks that the response stays true to the context it was given. To score retrieval itself, write a TRACE-level custom evaluator whose instructions judge the retrieved passages in `{context}` against the user's request.

### Listing Available Evaluators Programmatically

```python
for page in control_client.get_paginator("list_evaluators").paginate():
    for evaluator in page["evaluators"]:
        print(evaluator["evaluatorId"], evaluator["evaluatorName"])
```

---

## Custom Evaluators

Use custom evaluators when built-in ones don't cover your domain-specific quality criteria (e.g., financial accuracy, medical safety, brand voice compliance).

### Placeholder Reference

Each evaluation level supports a fixed set of placeholders (single braces) that get replaced with actual trace data:

| Level | Placeholder | Description |
|---|---|---|
| SESSION | `{context}` | User prompts, assistant responses, and tool calls across all turns |
| SESSION | `{available_tools}` | Available tool calls including ID, parameters, and description |
| TRACE | `{context}` | Previous turns + current turn's user prompt and tool calls |
| TRACE | `{assistant_turn}` | The assistant response for the current turn |
| TOOL_CALL | `{context}` | Previous turns + current turn's user prompt and prior tool calls |
| TOOL_CALL | `{tool_turn}` | The tool call under evaluation |
| TOOL_CALL | `{available_tools}` | Available tool calls including ID, parameters, and description |

> **Important:** Use single braces `{placeholder}`, not double braces `{{placeholder}}`. The instruction must include at least one placeholder.

### Create a Custom Evaluator (AWS SDK)

The `create_evaluator` API uses a nested `evaluatorConfig` structure with `llmAsAJudge` containing the instructions, rating scale, and model config:

```python
import boto3

control_client = boto3.client("bedrock-agentcore-control")

response = control_client.create_evaluator(
    evaluatorName="domain_accuracy",
    description="Evaluates domain-specific accuracy for financial queries",
    level="TRACE",
    evaluatorConfig={
        "llmAsAJudge": {
            "instructions": (
                "You are evaluating the domain-specific accuracy of the assistant's response "
                "in financial contexts. Consider:\n"
                "1. Are financial terms used correctly?\n"
                "2. Are calculations accurate?\n"
                "3. Are regulatory references correct?\n\n"
                "Context: {context}\n"
                "Candidate Response: {assistant_turn}"
            ),
            "ratingScale": {
                "numerical": [
                    {
                        "value": 1.0,
                        "label": "Very Good",
                        "definition": "Completely accurate, all facts and calculations correct"
                    },
                    {
                        "value": 0.75,
                        "label": "Good",
                        "definition": "Mostly accurate with minor issues"
                    },
                    {
                        "value": 0.5,
                        "label": "OK",
                        "definition": "Partially correct with notable errors"
                    },
                    {
                        "value": 0.25,
                        "label": "Poor",
                        "definition": "Significant errors or misconceptions"
                    },
                    {
                        "value": 0.0,
                        "label": "Very Poor",
                        "definition": "Completely incorrect or irrelevant"
                    }
                ]
            },
            "modelConfig": {
                "bedrockEvaluatorModelConfig": {
                    "modelId": "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
                    "inferenceConfig": {
                        "maxTokens": 500,
                        "temperature": 1.0
                    }
                }
            }
        }
    }
)

evaluator_arn = response["evaluatorArn"]
evaluator_id = evaluator_arn.split("/")[-1]
print(f"Created custom evaluator: {evaluator_id}")
```

### Custom Evaluator Config JSON Format

Save this as `custom_evaluator_config.json` and pass it to `aws bedrock-agentcore-control create-evaluator` with `--evaluator-name <name> --level TRACE --evaluator-config file://custom_evaluator_config.json`:

```json
{
    "llmAsAJudge": {
        "modelConfig": {
            "bedrockEvaluatorModelConfig": {
                "modelId": "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
                "inferenceConfig": {
                    "maxTokens": 500,
                    "temperature": 1.0
                }
            }
        },
        "instructions": "You are evaluating the quality of the assistant's response. Context: {context}\nCandidate Response: {assistant_turn}",
        "ratingScale": {
            "numerical": [
                {"value": 1.0, "label": "Very Good", "definition": "Completely accurate"},
                {"value": 0.75, "label": "Good", "definition": "Mostly accurate with minor issues"},
                {"value": 0.5, "label": "OK", "definition": "Partially correct"},
                {"value": 0.25, "label": "Poor", "definition": "Significant errors"},
                {"value": 0.0, "label": "Very Poor", "definition": "Completely incorrect"}
            ]
        }
    }
}
```

### Add a Custom Evaluator to an Online Config

After creating the evaluator, add it to your online evaluation config:

```python
import boto3

control_client = boto3.client("bedrock-agentcore-control")

# Get current evaluators
config = control_client.get_online_evaluation_config(
    onlineEvaluationConfigId="your-config-id"
)
current_evaluators = [e["evaluatorId"] for e in config.get("evaluators", [])]

# Add the custom evaluator
current_evaluators.append("domain_accuracy-XXXXXXXXXX")  # Use the ID from create_evaluator

control_client.update_online_evaluation_config(
    onlineEvaluationConfigId="your-config-id",
    evaluators=[{"evaluatorId": eid} for eid in current_evaluators]
)
```

Custom evaluators can then be used in both online and on-demand evaluations just like built-in ones.

> **Note:** The service automatically appends a standardization prompt to your instructions that enforces `reason` and `score` output fields. Do not include output formatting instructions in your evaluator instructions.

---

## Evaluation Results & Format

### Online Evaluation Results (CloudWatch Logs)

Online evaluation results are written to CloudWatch Logs at:

```
/aws/bedrock-agentcore/evaluations/results/{config-id}
```

> **Note:** The log group name uses the config ID (e.g., `a1b2c3d4-...`), not the config name. You can find the config ID in the `create_online_evaluation_config()` response or in the `list_online_evaluation_configs()` output.

Each log event contains a JSON object with OpenTelemetry-style attributes:

```json
{
  "attributes": {
    "gen_ai.evaluation.name": "Builtin.Helpfulness",
    "gen_ai.evaluation.score.value": 0.83,
    "gen_ai.evaluation.score.label": "Very Helpful",
    "gen_ai.evaluation.explanation": "The response directly addresses the user's question with relevant and actionable information...",
    "session.id": "session-456"
  },
  "traceId": "abc123def456",  // pragma: allowlist secret (example placeholder, not a real secret)
  "onlineEvaluationConfigId": "production_eval-XXXXXXXXXX"
}
```

### Key Fields

| Field | Description |
|---|---|
| `attributes.gen_ai.evaluation.name` | Evaluator ID (e.g., `Builtin.Helpfulness`) |
| `attributes.gen_ai.evaluation.score.value` | Numeric score from 0.0 to 1.0 |
| `attributes.gen_ai.evaluation.score.label` | Human-readable label (e.g., "Very Helpful") |
| `attributes.gen_ai.evaluation.explanation` | Detailed reasoning for the score |
| `attributes.session.id` | The agent session ID |
| `traceId` | The trace that was evaluated. Present on results from TRACE-level evaluators |
| `onlineEvaluationConfigId` | The online evaluation config that produced the result |

### On-Demand Evaluation Results

On-demand results are returned synchronously in the API response:

```json
{
  "evaluatorId": "Builtin.Helpfulness",
  "evaluatorName": "Builtin.Helpfulness",
  "value": 0.83,
  "label": "Very Helpful",
  "explanation": "The response directly addresses...",
  "tokenUsage": {
    "inputTokens": 958,
    "outputTokens": 211,
    "totalTokens": 1169
  }
}
```

---

## Downloading & Querying Results

### Query Results from CloudWatch (Python)

Use this to pull evaluation results for analysis, export, or dashboard display.

> **CloudWatch Logs quota:** `FilterLogEvents` is limited to 5 requests per second per account per region. For large result sets, add pagination delays or use CloudWatch Logs Insights for faster queries.

```python
import boto3
import json
from datetime import datetime, timedelta, timezone

cloudwatch_logs = boto3.client("logs")


def query_evaluation_results(config_id: str, days: int = 7) -> list[dict]:
    """Return the evaluation result events written for an online evaluation config."""
    log_group = f"/aws/bedrock-agentcore/evaluations/results/{config_id}"
    end_time = datetime.now(timezone.utc)
    start_time = end_time - timedelta(days=days)

    results = []
    next_token = None

    while True:
        params = {
            "logGroupName": log_group,
            "startTime": int(start_time.timestamp() * 1000),
            "endTime": int(end_time.timestamp() * 1000),
            "limit": 10000,
        }
        if next_token:
            params["nextToken"] = next_token

        response = cloudwatch_logs.filter_log_events(**params)

        for event in response.get("events", []):
            try:
                results.append(json.loads(event["message"]))
            except json.JSONDecodeError:
                continue

        next_token = response.get("nextToken")
        if not next_token:
            return results


config_id = "your-config-id"  # Replace with actual config ID from create/list
results = query_evaluation_results(config_id)
print(f"Retrieved {len(results)} evaluation results")
```

### Export Results to CSV

Use this to share results with stakeholders or import into spreadsheet tools.

```python
import csv

with open("evaluation_results.csv", "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["session_id", "trace_id", "evaluator", "score", "label", "explanation"])

    for result in results:
        attrs = result.get("attributes", {})
        writer.writerow([
            attrs.get("session.id", ""),
            result.get("traceId", ""),
            attrs.get("gen_ai.evaluation.name", ""),
            attrs.get("gen_ai.evaluation.score.value", ""),
            attrs.get("gen_ai.evaluation.score.label", ""),
            attrs.get("gen_ai.evaluation.explanation", ""),
        ])
```

### Compute Aggregate Metrics from Results

Use this to build summary statistics for dashboards or reports.

```python
from collections import defaultdict

evaluator_metrics = defaultdict(lambda: {"count": 0, "total_score": 0.0})

for result in results:
    attrs = result.get("attributes", {})
    evaluator = attrs.get("gen_ai.evaluation.name", "unknown")
    score = attrs.get("gen_ai.evaluation.score.value", 0.0)

    evaluator_metrics[evaluator]["count"] += 1
    evaluator_metrics[evaluator]["total_score"] += score

# Print per-evaluator averages
for evaluator, metrics in evaluator_metrics.items():
    avg = metrics["total_score"] / metrics["count"] if metrics["count"] > 0 else 0
    print(f"{evaluator}: avg={avg:.2f} ({metrics['count']} evaluations)")
```

### Score Distribution

Use this to understand the shape of your score data — are most scores clustered high, or is there a long tail of low scores?

```python
def compute_score_distribution(results):
    """Compute score distribution across standard bins."""
    bins = {
        "0.0-0.2": 0,
        "0.2-0.4": 0,
        "0.4-0.6": 0,
        "0.6-0.8": 0,
        "0.8-1.0": 0,
    }

    for result in results:
        score = result.get("attributes", {}).get("gen_ai.evaluation.score.value", 0.0)
        if score < 0.2:
            bins["0.0-0.2"] += 1
        elif score < 0.4:
            bins["0.2-0.4"] += 1
        elif score < 0.6:
            bins["0.4-0.6"] += 1
        elif score < 0.8:
            bins["0.6-0.8"] += 1
        else:
            bins["0.8-1.0"] += 1

    return bins

distribution = compute_score_distribution(results)
for range_label, count in distribution.items():
    print(f"  {range_label}: {count}")
```

---

## AI-Powered Analysis

Once you have evaluation results, you can use Amazon Bedrock foundation models to automatically analyze patterns in low-scoring evaluations and generate system prompt improvements. This closes the feedback loop:

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Evaluate  │────▶│   Identify  │────▶│   Improve   │────▶│  Deploy &   │
│   Agent     │     │   Patterns  │     │   Prompt    │     │  Re-evaluate│
└─────────────┘     └─────────────┘     └─────────────┘     └──────┬──────┘
       ▲                                                           │
       └───────────────────────────────────────────────────────────┘
                          Continuous improvement loop
```

```mermaid
sequenceDiagram
    participant You
    participant CW as CloudWatch Logs
    participant FM as Foundation Model (Bedrock)

    You->>CW: Query low-scoring evaluation results
    CW-->>You: Evaluation logs (scores, explanations)
    You->>FM: Analyze patterns in low-scoring results
    FM-->>You: Patterns, summary, recommendations
    You->>FM: Generate improved prompt based on patterns
    FM-->>You: Improved prompt + change explanations
    You->>You: Review, apply, and re-evaluate
```

### Pattern Analysis

Use this after you've accumulated evaluation results and want to understand why your agent is scoring low on certain evaluators.

> **Timing:** Pattern analysis with ~50 evaluation results typically takes 15–30 seconds depending on model and input size.

```python
import boto3
import json

bedrock_runtime = boto3.client("bedrock-runtime")

def analyze_evaluation_patterns(low_scoring_results: list[dict]) -> dict:
    """
    Analyze low-scoring evaluation results to identify failure patterns.
    
    Args:
        low_scoring_results: Evaluation result logs from CloudWatch
            (filtered to scores below your threshold, e.g., <= 0.5)
    
    Returns:
        Analysis with patterns, summary, and recommendations
    """
    # Format results for the model — include evaluator name, score, and explanation
    formatted = []
    for result in low_scoring_results[:50]:  # Limit to avoid token overflow
        attrs = result.get("attributes", {})
        formatted.append({
            "session_id": attrs.get("session.id", "unknown"),
            "evaluator": attrs.get("gen_ai.evaluation.name", "unknown"),
            "score": attrs.get("gen_ai.evaluation.score.value", 0.0),
            "label": attrs.get("gen_ai.evaluation.score.label", ""),
            "explanation": attrs.get("gen_ai.evaluation.explanation", ""),
        })

    system_prompt = """You are an expert at analyzing agent evaluation data to identify 
patterns and root causes of poor performance. For each pattern you identify:
1. Describe the pattern clearly
2. Count how frequently it occurs
3. List affected session IDs
4. Provide concrete evidence from the evaluation explanations

Return only JSON in this shape:
{"patterns": [{"pattern": "...", "frequency": 0, "evidence": "...", "affected_sessions": ["..."]}],
"summary": "...", "recommendations": ["..."]}"""

    response = bedrock_runtime.invoke_model(
        modelId="us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        body=json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": 4096,
            "system": system_prompt,
            "messages": [{"role": "user", "content": f"""
Analyze these {len(formatted)} low-scoring evaluations and identify common patterns:

{json.dumps(formatted, indent=2)}

Focus on: which evaluators score low consistently, common issues in explanations,
and actionable patterns across sessions."""}],
            "temperature": 0.7,
        }),
    )

    response_body = json.loads(response["body"].read())
    analysis_text = response_body["content"][0]["text"]

    # Parse JSON from response (strip markdown fences if present)
    analysis_text = analysis_text.strip().strip("`").removeprefix("json").strip()
    return json.loads(analysis_text)
```

### System Prompt Improvement

Use this after pattern analysis to automatically generate a better system prompt that addresses the identified issues.

> **Timing:** Prompt improvement generation typically takes 20–60 seconds, as the model produces a complete revised prompt with explanations.

```python
def generate_prompt_improvement(current_prompt: str, analysis: dict) -> dict:
    """
    Generate an improved system prompt based on analysis of failure patterns.
    
    Args:
        current_prompt: The agent's current system prompt
        analysis: Output from analyze_evaluation_patterns()
    
    Returns:
        Dict with improvedPrompt and list of changes with reasoning
    """
    system_prompt = """You are an expert at improving system prompts for AI agents.
Generate specific improvements based on identified failure patterns.
For each change, explain the reasoning and expected impact.

Return JSON: {"improvedPrompt": "...", "changes": [{"section": "...", 
"reasoning": "...", "impact": "..."}]}"""

    # Truncate pattern evidence to stay within token limits
    analysis_summary = {
        "summary": analysis.get("summary", ""),
        "patterns": [
            {
                "pattern": p["pattern"],
                "frequency": p["frequency"],
                "evidence": p["evidence"][:500],
            }
            for p in analysis.get("patterns", [])[:10]
        ],
        "recommendations": analysis.get("recommendations", [])[:10],
    }

    response = bedrock_runtime.invoke_model(
        modelId="us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        body=json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": 8192,
            "system": system_prompt,
            "messages": [{"role": "user", "content": f"""
Current System Prompt:
{current_prompt}

Performance Analysis:
{json.dumps(analysis_summary, indent=2)}

Generate an improved prompt that addresses these issues."""}],
            "temperature": 0.7,
        }),
    )

    response_body = json.loads(response["body"].read())
    result_text = response_body["content"][0]["text"]
    result_text = result_text.strip().strip("`").removeprefix("json").strip()
    return json.loads(result_text)
```

### End-to-End Workflow

Putting it all together — from querying results to generating an improved prompt:

```python
# 1. Query low-scoring evaluation results (see "Downloading & Querying Results")
results = query_evaluation_results("your-config-id", days=30)
low_scoring = [
    r for r in results
    if r.get("attributes", {}).get("gen_ai.evaluation.score.value", 1.0) <= 0.5
]
print(f"Found {len(low_scoring)} low-scoring evaluations")
if not low_scoring:
    raise SystemExit("No low-scoring evaluations to analyze.")

# 2. Analyze patterns (~15-30 seconds)
analysis = analyze_evaluation_patterns(low_scoring)
print(f"Identified {len(analysis['patterns'])} patterns")
for pattern in analysis["patterns"]:
    print(f"  - {pattern['pattern']} (frequency: {pattern['frequency']})")

# 3. Generate prompt improvement (~20-60 seconds)
current_prompt = "You are a helpful assistant..."  # your agent's current prompt
improvement = generate_prompt_improvement(current_prompt, analysis)
print(f"\nSuggested {len(improvement['changes'])} changes:")
for change in improvement["changes"]:
    print(f"  Section: {change['section']}")
    print(f"  Reasoning: {change['reasoning']}")
    print(f"  Impact: {change['impact']}\n")

# 4. Review and apply the improved prompt
print("Improved prompt:")
print(improvement["improvedPrompt"])
```

---

## Retrieving Sessions, Traces & Spans (Observability)

AgentCore Runtime emits OpenTelemetry spans to CloudWatch. Use the session ID to correlate traces from the same conversation.

### Session / Trace / Span Hierarchy

```
Session (conversation)
├── Trace 1 (user turn)
│   ├── Span: agent_planning (root)
│   ├── Span: tool_call → search_api
│   ├── Span: tool_result ← search_api
│   └── Span: agent_response
├── Trace 2 (user turn)
│   ├── Span: agent_planning (root)
│   └── Span: agent_response
└── Trace 3 (user turn)
    ├── Span: agent_planning (root)
    ├── Span: tool_call → database_query
    ├── Span: tool_result ← database_query
    └── Span: agent_response
```

AgentCore Runtime writes spans to the `aws/spans` log group and log events to the runtime's log group, `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`. Each record carries the runtime's `service.name`, `<runtime-name>.DEFAULT`, and the `session.id` attribute. The examples below query both log groups with CloudWatch Logs Insights and work for any runtime, including the ones this template deploys.

### Run a Logs Insights query

```python
import json
import re
import time
from collections import defaultdict

import boto3

logs_client = boto3.client("logs")
control_client = boto3.client("bedrock-agentcore-control")

SPANS_LOG_GROUP = "aws/spans"


def run_insights_query(log_groups, query, hours, timeout_seconds=120):
    """Run a CloudWatch Logs Insights query and return each row as a dict."""
    end_time = int(time.time())
    query_id = logs_client.start_query(
        logGroupNames=log_groups,
        startTime=end_time - hours * 3600,
        endTime=end_time,
        queryString=query,
    )["queryId"]
    deadline = time.monotonic() + timeout_seconds
    while True:
        response = logs_client.get_query_results(queryId=query_id)
        if response["status"] not in ("Scheduled", "Running"):
            break
        if time.monotonic() > deadline:
            logs_client.stop_query(queryId=query_id)
            raise TimeoutError(f"Logs Insights query {query_id} still running after {timeout_seconds}s")
        time.sleep(1)
    if response["status"] != "Complete":
        raise RuntimeError(f"Logs Insights query ended with status {response['status']}")
    return [{field["field"]: field["value"] for field in row} for row in response["results"]]


def service_name(runtime_id, endpoint="DEFAULT"):
    """Return the service.name that a runtime writes on its spans."""
    runtime = control_client.get_agent_runtime(agentRuntimeId=runtime_id)
    return f"{runtime['agentRuntimeName']}.{endpoint}"
```

### List sessions

This query feeds a session explorer: one row per session, newest first. Like the CLI, the examples look back 7 days by default.

```python
def list_sessions(runtime_id, hours=168):
    """Summarize a runtime's recent sessions, newest first."""
    query = f"""
        filter resource.attributes.service.name = '{service_name(runtime_id)}'
        | stats count(*) as spanCount, count_distinct(traceId) as traceCount,
                min(@timestamp) as firstSeen, max(@timestamp) as lastSeen
          by attributes.session.id as sessionId
        | sort lastSeen desc
        | limit 100"""
    rows = run_insights_query([SPANS_LOG_GROUP], query, hours)
    return [row for row in rows if row.get("sessionId")]
```

### Retrieve the spans for a session

The function returns the spans and log events for a session. Pass the result to `evaluate`, or to `build_trace_tree` below.

```python
def get_session_spans(runtime_id, session_id, hours=168, endpoint="DEFAULT"):
    """Return the OpenTelemetry documents recorded for one session, oldest first."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", session_id):
        raise ValueError(f"Unexpected session ID: {session_id!r}")
    query = f"""
        fields @message
        | filter resource.attributes.service.name = '{service_name(runtime_id, endpoint)}'
        | filter attributes.session.id = '{session_id}'
        | sort @timestamp asc
        | limit 10000"""
    runtime_log_group = f"/aws/bedrock-agentcore/runtimes/{runtime_id}-{endpoint}"
    documents = []
    for log_group in (SPANS_LOG_GROUP, runtime_log_group):
        try:
            rows = run_insights_query([log_group], query, hours)
        except logs_client.exceptions.ResourceNotFoundException:
            continue
        documents.extend(json.loads(row["@message"]) for row in rows)
    return documents
```

### Build a trace timeline

Spans have `traceId`, `spanId`, `parentSpanId`, `name`, `startTimeUnixNano`, and `durationNano`. Log events have `timeUnixNano` instead of `startTimeUnixNano`, so this function skips them.

```python
def build_trace_tree(documents):
    """Group spans by trace and nest each span under its parent."""
    spans_by_trace = defaultdict(list)
    for document in documents:
        if document.get("spanId") and "startTimeUnixNano" in document:
            spans_by_trace[document["traceId"]].append(document)

    traces = {}
    for trace_id, spans in spans_by_trace.items():
        span_ids = {span["spanId"] for span in spans}
        children = defaultdict(list)
        for span in sorted(spans, key=lambda span: span.get("startTimeUnixNano", 0)):
            parent = span.get("parentSpanId")
            children[parent if parent in span_ids else None].append(span)

        def to_node(span):
            return {
                "name": span["name"],
                "spanId": span["spanId"],
                "durationMs": span.get("durationNano", 0) / 1e6,
                "children": [to_node(child) for child in children[span["spanId"]]],
            }

        traces[trace_id] = [to_node(root) for root in children[None]]
    return traces


sessions = list_sessions(runtime_id)
if not sessions:
    raise SystemExit("No sessions in the lookback window.")
for trace_id, roots in build_trace_tree(get_session_spans(runtime_id, sessions[0]["sessionId"])).items():
    print(trace_id, [root["name"] for root in roots])
```

For a runtime deployed from an AgentCore CLI project, the CLI also prints traces. Run these commands from the project directory, with `RUNTIME_NAME` set to the runtime's name in the project:

```sh
agentcore traces runtime list --name "$RUNTIME_NAME" --since 1h
agentcore traces runtime get "$TRACE_ID" --name "$RUNTIME_NAME" --since 1h --output trace.json
```

---

## Building a Dashboard

With evaluation results and observability data, you can build a dashboard to monitor agent performance. Here's a high-level overview of the key components and data flow.

### Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        Dashboard UI                             │
│                                                                 │
│  ┌───────────────┐  ┌──────────────┐  ┌────────────────────┐    │
│  │ Summary Tiles │  │ Score Dist.  │  │ Per-Evaluator      │    │
│  │ • Total evals │  │ Chart        │  │ Metrics            │    │
│  │ • Avg score   │  │ (bar chart)  │  │ (color-coded)      │    │
│  │ • Low/High    │  │              │  │                    │    │
│  └───────────────┘  └──────────────┘  └────────────────────┘    │
│                                                                 │
│  ┌──────────────────────────┐  ┌───────────────────────────┐    │
│  │ Session Explorer         │  │ On-Demand Eval Panel      │    │
│  │ • Browse sessions        │  │ • Select evaluators       │    │
│  │ • Filter by score/date   │  │ • Run against session     │    │
│  │ • View trace timeline    │  │ • View scores/explanations│    │
│  └──────────────────────────┘  └───────────────────────────┘    │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │ AI Analysis Panel                                        │   │
│  │ • Trigger pattern analysis on low-scoring results        │   │
│  │ • View identified patterns and recommendations           │   │
│  │ • Generate and review prompt improvements                │   │
│  └──────────────────────────────────────────────────────────┘   │
└──────────────────────────────┬──────────────────────────────────┘
                               │
                               ▼
┌──────────────────────────────────────────────────────────────────┐
│                        Backend API                               │
│                                                                  │
│  AgentCore control API   CloudWatch Logs       AgentCore API     │
│  • Evaluation configs    • Evaluation results  • Evaluate spans  │
│                          • Traces and spans                      │
│  • create/update/delete                                          │
└──────────────────────────────────────────────────────────────────┘
```

### Key Dashboard Components

| Component | Data Source | What It Shows |
|---|---|---|
| Summary Tiles | Aggregated CloudWatch results | Total evaluations, average score, low-score count (< 0.5), high-score count (≥ 0.8) |
| Score Distribution | Aggregated CloudWatch results | Bar chart of scores across bins (0.0–0.2, 0.2–0.4, etc.) |
| Per-Evaluator Metrics | Aggregated CloudWatch results | Each evaluator's average score and count, color-coded (green ≥ 0.8, yellow ≥ 0.6, red < 0.6) |
| Session Explorer | CloudWatch Logs Insights, joined with evaluation results by `session.id` | Browsable list of sessions with trace counts, timestamps, and scores |
| Trace Viewer | CloudWatch Logs Insights | Timeline visualization of traces and spans, showing parent-child hierarchy |
| On-Demand Eval Panel | AgentCore `evaluate` API | Select evaluators, run against a session, display scores and explanations |
| AI Analysis Panel | Bedrock `invoke_model` | Pattern analysis, recommendations, prompt improvement suggestions |

### Data Flow

```mermaid
graph TD
    A[Dashboard loads] --> B[Fetch evaluation configs]
    B --> C{Configs found?}
    C -->|Yes| D[Fetch metrics per config from CloudWatch]
    C -->|No| E[Show setup banner]
    D --> F[Aggregate across configs]
    F --> G[Display summary tiles + charts + evaluator breakdown]
    
    H[User selects session] --> I[Fetch traces via CloudWatch Logs Insights]
    I --> J[Display trace timeline viewer]
    
    K[User clicks Run Evaluation] --> L[Call Evaluate with session spans per evaluator]
    L --> M[Display scores + explanations]
    
    N[User triggers AI Analysis] --> O[Query low-scoring results from CloudWatch]
    O --> P[Send to foundation model for pattern analysis]
    P --> Q[Display patterns + recommendations]
    Q --> R[Generate prompt improvement]
```

### Aggregating Metrics Across Configs

If you have multiple evaluation configs (e.g., separate configs for different evaluator sets), aggregate their metrics for a unified dashboard view.

```python
def aggregate_metrics(all_config_metrics: list[dict]) -> dict:
    """Combine metrics from multiple evaluation configs."""
    total_evals = 0
    weighted_score_sum = 0.0
    combined_distribution = {}
    combined_evaluators = {}

    for metrics in all_config_metrics:
        count = metrics["totalEvaluations"]
        if count == 0:
            continue

        total_evals += count
        weighted_score_sum += metrics["averageScore"] * count

        for bin_key, bin_count in metrics.get("scoreDistribution", {}).items():
            combined_distribution[bin_key] = combined_distribution.get(bin_key, 0) + bin_count

        for eval_id, eval_metrics in metrics.get("evaluatorMetrics", {}).items():
            if eval_id not in combined_evaluators:
                combined_evaluators[eval_id] = {"count": 0, "totalScore": 0.0}
            combined_evaluators[eval_id]["count"] += eval_metrics["count"]
            combined_evaluators[eval_id]["totalScore"] += eval_metrics["totalScore"]

    # Compute averages
    for eval_id in combined_evaluators:
        m = combined_evaluators[eval_id]
        m["averageScore"] = m["totalScore"] / m["count"] if m["count"] > 0 else 0.0

    return {
        "totalEvaluations": total_evals,
        "averageScore": weighted_score_sum / total_evals if total_evals > 0 else 0.0,
        "scoreDistribution": combined_distribution,
        "evaluatorMetrics": combined_evaluators,
    }
```

---

## Best Practices

### Cost Optimization

#### Sampling Rate Strategy

| Environment | Recommended Rate | Rationale |
|---|---|---|
| Development | 100% | Full visibility during testing |
| Staging | 25–50% | Good coverage for QA |
| Production | 5–10% | Cost-effective monitoring |

#### Evaluator Selection Strategy

Start with a small set of core evaluators and expand as needed:

1. **Start with 3 core evaluators**: `Helpfulness`, `Correctness`, `GoalSuccessRate`
2. **Add safety evaluators for production**: `Harmfulness`, `Stereotyping`
3. **Add quality evaluators as needed**: `Faithfulness`, `Coherence`, `InstructionFollowing`
4. **Add tool evaluators if using tools**: `ToolSelectionAccuracy`, `ToolParameterAccuracy`

Each online evaluation config supports up to 10 evaluators.

#### Token Usage

- Built-in evaluators use efficient prompts (~1,000 tokens per evaluation)
- SESSION-level evaluators cost more (evaluate entire conversation)
- TRACE-level evaluators are more granular (per response)
- TOOL_CALL-level evaluators are the most targeted (per tool invocation)

#### CloudWatch Logs Costs

Online evaluation results are stored in CloudWatch Logs, which incurs:
- **Ingestion:** $0.50 per GB ingested
- **Storage:** $0.03 per GB per month (default retention: never expire)

To control costs, set a retention policy on evaluation log groups:

```python
cloudwatch_logs.put_retention_policy(
    logGroupName=f"/aws/bedrock-agentcore/evaluations/results/{config_id}",
    retentionInDays=90  # Keep results for 90 days
)
```

### Operational Tips

#### Time Estimates for Common Operations

| Operation | Typical Duration |
|---|---|
| Create online evaluation config | 10–30 seconds |
| First results appear in CloudWatch | A few minutes after a session has been inactive for the session timeout (15 minutes by default) |
| On-demand evaluation (1 evaluator, 1 session) | 5–15 seconds |
| On-demand evaluation (3 evaluators, 1 session) | 15–45 seconds |
| AI pattern analysis (~50 results) | 15–30 seconds |
| AI prompt improvement generation | 20–60 seconds |

#### Naming Conventions

Use consistent naming across your codebase:

| Concept | Python variable | JSON (API responses) |
|---|---|---|
| Runtime identifier | `runtime_id` | `agentRuntimeId` |
| Config identifier | `config_id` | `onlineEvaluationConfigId` |
| Session identifier | `session_id` | `sessionId` |
| Evaluator identifier | `evaluator_id` | `evaluatorId` |

> **Note:** Boto3 method names use `snake_case`. Request parameters and response fields use the names in the service API, such as `onlineEvaluationConfigId`.

#### Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| No metrics appearing | A session is evaluated only after it has been inactive for the session timeout (15 minutes by default) | Wait and refresh; verify `executionStatus` is `ENABLED` |
| `AccessDeniedException` on evaluation API calls | Missing IAM permissions | Attach the [caller permissions](#caller-permissions) policy. For online evaluation, also check the [service execution role](#create-the-service-execution-role) |
| `LogEventMissingException` in an `evaluate` result | The input has spans but not the runtime's log events | Include the runtime log group's documents; see [Retrieve the spans for a session](#retrieve-the-spans-for-a-session) |
| `ResourceNotFoundException` on log group | No evaluations have run yet | Invoke your agent to generate sessions, then wait |
| Low evaluation counts vs. session count | Sampling rate too low | Increase `samplingPercentage` or generate more agent traffic |
| `FilterLogEvents` throttled | CloudWatch 5 req/sec limit | Add pagination delays or use CloudWatch Logs Insights |

---

## References

- [AgentCore Evaluations Documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations.html)
- [CreateOnlineEvaluationConfig API](https://docs.aws.amazon.com/bedrock-agentcore-control/latest/APIReference/API_CreateOnlineEvaluationConfig.html)
- [Evaluate API](https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_Evaluate.html)
- [AgentCore Samples Repository](https://github.com/awslabs/agentcore-samples)
- [Fullstack Solution Template for AgentCore](https://github.com/awslabs/fullstack-solution-template-for-agentcore)
- [CloudWatch Logs Pricing](https://aws.amazon.com/cloudwatch/pricing/)
- [Bedrock Supported Regions](https://docs.aws.amazon.com/bedrock/latest/userguide/bedrock-regions.html)

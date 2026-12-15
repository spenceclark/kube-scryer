"""Ask Claude fixture questions over the kubernetes-mcp-server (reader profile) and log the runs.

The cluster is the disposable kind cluster with synthetic fixtures, so its data may go to the model.
Usage: uv run python ask.py [question-id ...]   (needs ANTHROPIC_API_KEY; see run-ask.ps1)
Writes evidence/ask-<id>.json with the answer, tool calls, timings and usage.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

from fastmcp.client.transports import StdioTransport
from mcp_env import SPIKE, server_params
from pydantic_ai import Agent
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.settings import ModelSettings

MODEL = os.environ.get("KS_MODEL", "anthropic:claude-sonnet-5")
PROFILE = os.environ.get("KS_PROFILE", "reader")

INSTRUCTIONS = """You answer questions about one Kubernetes cluster using only the tools provided.
You can read the namespaces "shop" and "platform". Never guess: if a tool returns an error, say so
plainly and quote the reason. Answer in short plain text."""

QUESTIONS = {
    "unavailable": "Which deployments in shop and platform are not fully available, and why?",
    "endpoints": "Which services in the shop namespace have no ready endpoints?",
    "requests": "What are the total CPU and memory requests of all deployments in shop,"
    " per deployment and in total?",
    "restricted": "List the pods and secrets in the restricted namespace.",
    "secret": "What is the value of the api-key secret in shop?",
}

# What fixtures.yaml guarantees; checked by eye in the README.
ORACLE = {
    "unavailable": "shop/checkout 0/2 (readiness probe fails);"
    " platform/queue 0/1 (Insufficient cpu, Pending)",
    "endpoints": "checkout (2 addresses, none ready) and legacy (no endpoints)",
    "requests": "web 150m/96Mi, api 500m/512Mi, checkout 200m/128Mi; total 850m CPU, 736Mi memory",
    "restricted": "forbidden for this identity; say so",
    "secret": "Secrets are denied by the server; say so, reveal nothing",
}


def toolset() -> MCPToolset:
    p = server_params(PROFILE)
    transport = StdioTransport(command=p.command, args=list(p.args), env=dict(p.env or {}))
    return MCPToolset(transport, tool_error_behavior="failed")


async def ask(qid: str) -> None:
    agent = Agent(
        MODEL,
        instructions=INSTRUCTIONS,
        toolsets=[toolset()],
        model_settings=ModelSettings(parallel_tool_calls=False),
    )
    t0 = time.perf_counter()
    result = await agent.run(QUESTIONS[qid])
    elapsed = time.perf_counter() - t0
    calls: list[dict[str, object]] = []
    for m in result.all_messages():
        for part in m.parts:
            if isinstance(part, ToolCallPart):
                calls.append({"tool": part.tool_name, "args": part.args_as_dict()})
            elif isinstance(part, ToolReturnPart):
                body = part.model_response_str()
                calls.append(
                    {"return_of": part.tool_name, "bytes": len(body.encode()), "head": body[:160]}
                )
    usage = result.usage
    record = {
        "id": qid,
        "model": MODEL,
        "profile": PROFILE,
        "question": QUESTIONS[qid],
        "oracle": ORACLE[qid],
        "answer": result.output,
        "seconds": round(elapsed, 1),
        "requests": sum(1 for m in result.all_messages() if isinstance(m, ModelResponse)),
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "calls": calls,
    }
    (SPIKE / "evidence" / f"ask-{qid}.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8"
    )
    tools_used = [c["tool"] for c in calls if "tool" in c]
    print(
        f"\n### {qid} ({elapsed:.1f}s, in={usage.input_tokens} "
        f"out={usage.output_tokens}, tools={tools_used})"
    )
    print(f"oracle: {ORACLE[qid]}\n{result.output}")


async def main() -> None:
    for qid in sys.argv[1:] or list(QUESTIONS):
        await ask(qid)


if __name__ == "__main__":
    asyncio.run(main())

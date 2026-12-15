"""The spike 5 agent: fixture tools plus a generated OpenUI prompt (Kubernetes or stock library).

KS_LIBRARY=k8s (default) uses openui_prompt_k8s.txt, generated from web/src/library.ts;
KS_LIBRARY=stock uses openui_prompt_stock.txt from the same module's stock export.
"""

import os
from pathlib import Path
from typing import Any

import fixtures
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

HERE = Path(__file__).parent
MODEL = os.environ.get("KS_MODEL", "anthropic:claude-sonnet-5")

INSTRUCTIONS = """\
You are KubeScryer, a read-only Kubernetes exploration assistant.
Every value you show must come from a tool result; never invent pods, numbers or units.
Answer with ONE complete openui-lang program (root = Card(...)) after you have the data.
Metrics (current usage) are not available in this cluster.
"""


def prompt_for(library: str) -> str:
    return (HERE / f"openui_prompt_{library}.txt").read_text(encoding="utf-8")


def build_agent(library: str) -> Agent[None, str]:
    agent = Agent(
        MODEL,
        instructions=[INSTRUCTIONS, prompt_for(library)],
        model_settings=ModelSettings(parallel_tool_calls=False),
    )

    @agent.tool_plain
    def list_pods(namespace: str) -> list[dict[str, Any]] | dict[str, str]:
        """Pods in a namespace with status, ready flag, restarts, reason and owning deployment."""
        if namespace not in fixtures.PODS:
            return {"error": f"namespace {namespace!r} not found or not permitted"}
        return fixtures.PODS[namespace]

    @agent.tool_plain
    def workload_resources(namespace: str) -> list[dict[str, Any]] | dict[str, str]:
        """Per-pod CPU/memory requests and limits per deployment, as raw Kubernetes quantities,
        with replica counts. Current usage is not available (no metrics API)."""
        if namespace not in fixtures.WORKLOADS:
            return {"error": f"namespace {namespace!r} not found or not permitted"}
        return fixtures.WORKLOADS[namespace]

    @agent.tool_plain
    def list_services(namespace: str) -> list[dict[str, Any]] | dict[str, str]:
        """Services with ready and not-ready endpoint counts (from EndpointSlice conditions)."""
        if namespace not in fixtures.SERVICES:
            return {"error": f"namespace {namespace!r} not found or not permitted"}
        return fixtures.SERVICES[namespace]

    return agent

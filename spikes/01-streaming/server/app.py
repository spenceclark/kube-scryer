"""Spike 1: Pydantic AI agent streamed to the OpenUI Agent Interface over AG-UI.

Run with:  uv run uvicorn app:app --host 127.0.0.1 --port 8001
"""

import asyncio
import json
import os
import time
from collections.abc import AsyncIterable, AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pydantic_ai import Agent, AgentRunResult, ModelRetry
from pydantic_ai.ui.ag_ui import AGUIAdapter

HERE = Path(__file__).parent
TRACE_DIR = HERE / "traces"
TRACE_DIR.mkdir(exist_ok=True)

MODEL = os.environ.get("KS_MODEL", "anthropic:claude-sonnet-5")
SLOW_TOOL_SECONDS = float(os.environ.get("KS_SLOW_SECONDS", "8"))
# If set, the backend aborts the HTTP stream after this many SSE events (stream-failure test).
FAIL_AFTER_EVENTS = int(os.environ.get("KS_FAIL_AFTER_EVENTS", "0"))

OPENUI_PROMPT = (HERE / "openui_prompt.txt").read_text(encoding="utf-8")

DOMAIN_INSTRUCTIONS = """\
You are KubeScryer, a read-only Kubernetes exploration assistant.
Always call the provided tools to fetch cluster data before answering; never invent values.
Every number you show must come from a tool result. If a tool fails, say so in the UI
with a warning Callout rather than guessing.
After gathering data, respond ONLY in openui-lang as described below.
"""


class Deployment(BaseModel):
    namespace: str
    name: str
    desired_replicas: int
    available_replicas: int
    image: str


FIXTURE: list[Deployment] = [
    Deployment(
        namespace="shop",
        name="frontend",
        desired_replicas=3,
        available_replicas=3,
        image="ghcr.io/acme/frontend:1.4.2",
    ),
    Deployment(
        namespace="shop",
        name="checkout",
        desired_replicas=2,
        available_replicas=0,
        image="ghcr.io/acme/checkout:2.0.0",
    ),
    Deployment(
        namespace="shop",
        name="cart",
        desired_replicas=2,
        available_replicas=1,
        image="ghcr.io/acme/cart:0.9.7",
    ),
    Deployment(
        namespace="platform",
        name="ingress-gateway",
        desired_replicas=2,
        available_replicas=2,
        image="ghcr.io/acme/gateway:5.1.0",
    ),
    Deployment(
        namespace="platform",
        name="metrics-agent",
        desired_replicas=1,
        available_replicas=1,
        image="ghcr.io/acme/metrics:0.3.1",
    ),
]

agent = Agent(MODEL, instructions=[DOMAIN_INSTRUCTIONS, OPENUI_PROMPT])


def log(event: str, **fields: Any) -> None:
    print(json.dumps({"t": round(time.monotonic(), 3), "event": event, **fields}), flush=True)


@agent.tool_plain
async def list_deployments(namespace: str = "") -> list[Deployment]:
    """List Kubernetes deployments with desired and available replica counts.

    Args:
        namespace: Namespace to list. Empty string means all namespaces.
    """
    log("tool.start", tool="list_deployments", namespace=namespace)
    try:
        if namespace == "broken":
            raise ModelRetry("Forbidden: cannot list deployments in namespace 'broken'.")
        if namespace == "crash":
            raise RuntimeError("Simulated tool crash: Kubernetes API connection reset")
        if namespace == "slow":
            await asyncio.sleep(SLOW_TOOL_SECONDS)
        result = [d for d in FIXTURE if not namespace or d.namespace == namespace]
    except asyncio.CancelledError:
        log("tool.cancelled", tool="list_deployments")
        raise
    log("tool.end", tool="list_deployments", rows=len(result))
    return result


app = FastAPI()


async def traced(body: AsyncIterable[Any], trace_path: Path, run_id: str) -> AsyncIterator[Any]:
    """Pass SSE chunks through unchanged, recording each AG-UI event with a timestamp."""
    start = time.monotonic()
    count = 0
    with trace_path.open("a", encoding="utf-8") as trace:
        try:
            async for chunk in body:
                text = chunk if isinstance(chunk, str) else bytes(chunk).decode()
                for line in text.splitlines():
                    if line.startswith("data: "):
                        count += 1
                        event = json.loads(line[6:])
                        record = {"run": run_id, "ms": round((time.monotonic() - start) * 1000)}
                        trace.write(json.dumps({**record, **summarise(event)}) + "\n")
                        trace.flush()
                yield chunk
                if FAIL_AFTER_EVENTS and count >= FAIL_AFTER_EVENTS:
                    log("stream.injected_failure", run=run_id, after=count)
                    raise RuntimeError("Injected stream failure")
        except asyncio.CancelledError:
            log("stream.cancelled", run=run_id, events=count)
            trace.write(json.dumps({"run": run_id, "type": "CLIENT_DISCONNECTED"}) + "\n")
            raise
    log("stream.done", run=run_id, events=count)


def summarise(event: dict[str, Any]) -> dict[str, Any]:
    keep = ("type", "toolCallName", "toolCallId", "messageId", "message")
    out = {k: event[k] for k in keep if k in event}
    if "delta" in event:
        out["delta"] = event["delta"][:60]
    if "content" in event:
        out["content"] = str(event["content"])[:80]
    return out


@app.post("/api/chat")
async def chat(request: Request) -> Response:
    raw = await request.body()
    payload = json.loads(raw)
    run_id = payload.get("runId", "unknown")
    (TRACE_DIR / f"request-{run_id}.json").write_bytes(raw)
    log("run.start", run=run_id, messages=len(payload.get("messages", [])))

    def record_usage(result: AgentRunResult[Any]) -> None:
        usage = result.usage()
        log(
            "run.usage",
            run=run_id,
            model=MODEL,
            requests=usage.requests,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
        )

    response = await AGUIAdapter[None, str].dispatch_request(
        request, agent=agent, on_complete=record_usage
    )
    if isinstance(response, StreamingResponse):
        response.body_iterator = traced(
            response.body_iterator, TRACE_DIR / f"trace-{run_id}.jsonl", run_id
        )
    return response


# Same-origin distribution mode: serve the built frontend when present (npm run build in ../web).
WEB_DIST = HERE.parent / "web" / "dist"
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

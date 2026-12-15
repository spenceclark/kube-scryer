"""Spike 2: several streamed visual sections in one turn.

POST /api/chat                      real Pydantic AI run (model from KS_MODEL)
POST /api/chat?mode=synthetic&variant=ok|fail|crash|truncated   scripted AG-UI stream
/api/threads/...                    minimal restStorage backend, so finished turns replay
GET  /api/stats                     how many model runs / synthetic runs / replays happened

Run with:  ./run-server.ps1   (http://127.0.0.1:8002)
"""

import asyncio
import json
import os
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterable, AsyncIterator
from pathlib import Path
from typing import Any

import fixtures
import synthetic
from ag_ui.core import Message
from ag_ui.encoder import EventEncoder
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter
from pydantic_ai import Agent, AgentRunResult
from pydantic_ai.settings import ModelSettings
from pydantic_ai.ui.ag_ui import AGUIAdapter

HERE = Path(__file__).parent
TRACE_DIR = HERE / "traces"
TRACE_DIR.mkdir(exist_ok=True)
STORE_PATH = HERE / "threads.json"

MODEL = os.environ.get("KS_MODEL", "anthropic:claude-sonnet-5")
SLOW_SECONDS = float(os.environ.get("KS_SLOW_SECONDS", "8"))
ENDPOINTS_MODE = os.environ.get("KS_ENDPOINTS_MODE", "ok")  # ok | forbidden | crash

OPENUI_PROMPT = (HERE / "openui_prompt.txt").read_text(encoding="utf-8")

SECTION_INSTRUCTIONS = """\
You are KubeScryer, a read-only Kubernetes exploration assistant.
Every number you show must come from a tool result; never invent values.

Multi-part questions are answered SECTION BY SECTION so the user sees results early:
1. Call the tool needed for the first part.
2. As soon as its result arrives, write that part's answer as one complete, standalone
   openui-lang program (with its own `root = Card(...)`). Do not wait for other data.
3. Only then call the tool for the next part, and repeat.
Each program you write is rendered as its own block; never repeat or revise an earlier block.
If a tool fails, write a short section with an error Callout for that part and continue.
"""

# Without this the model may fetch everything in parallel first and write one combined
# program at the end, which defeats early sections (observed with claude-sonnet-5).
PARALLEL_TOOLS = os.environ.get("KS_PARALLEL_TOOLS", "0") == "1"
agent = Agent(
    MODEL,
    instructions=[SECTION_INSTRUCTIONS, OPENUI_PROMPT],
    model_settings=ModelSettings(parallel_tool_calls=PARALLEL_TOOLS),
)


def log(event: str, **fields: Any) -> None:
    print(json.dumps({"t": round(time.monotonic(), 3), "event": event, **fields}), flush=True)


@agent.tool_plain
async def list_unhealthy_deployments() -> list[fixtures.Deployment]:
    """List deployments whose available replicas are below the desired count, all namespaces."""
    log("tool.start", tool="list_unhealthy_deployments")
    return [d for d in fixtures.DEPLOYMENTS if d.available_replicas < d.desired_replicas]


@agent.tool_plain
async def cpu_requests_by_namespace() -> dict[str, int]:
    """Total container CPU requests per namespace, in millicores (already summed for you)."""
    log("tool.start", tool="cpu_requests_by_namespace")
    totals: defaultdict[str, int] = defaultdict(int)
    for r in fixtures.REQUESTS:
        totals[r.namespace] += fixtures.cpu_millicores(r.cpu_request)
    return dict(sorted(totals.items()))


@agent.tool_plain
async def services_without_ready_endpoints() -> list[fixtures.Service] | dict[str, str]:
    """List services that have zero ready endpoints. This call is slow.

    Returns {"error": ...} instead of a list when the data could not be retrieved.
    """
    log("tool.start", tool="services_without_ready_endpoints", mode=ENDPOINTS_MODE)
    try:
        await asyncio.sleep(SLOW_SECONDS)
    except asyncio.CancelledError:
        log("tool.cancelled", tool="services_without_ready_endpoints")
        raise
    if ENDPOINTS_MODE == "forbidden":
        # Reported as data, not raised: a raised error would end the whole run (RUN_ERROR)
        # and lose the sections still to come.
        log("tool.end", tool="services_without_ready_endpoints", error="forbidden")
        return {"error": "endpointslices.discovery.k8s.io is forbidden for this identity"}
    if ENDPOINTS_MODE == "crash":
        raise RuntimeError("Kubernetes API connection reset")
    log("tool.end", tool="services_without_ready_endpoints")
    return [s for s in fixtures.SERVICES if s.ready_endpoints == 0]


# --------------------------------------------------------------------------------------------
# Thread storage (restStorage contract) — a JSON file, enough to prove replay.

_messages_adapter = TypeAdapter(list[Message])
STATS = {"model_runs": 0, "synthetic_runs": 0, "message_loads": 0}


def load_store() -> dict[str, Any]:
    if STORE_PATH.exists():
        return json.loads(STORE_PATH.read_text(encoding="utf-8"))
    return {"threads": {}}


def save_store(store: dict[str, Any]) -> None:
    STORE_PATH.write_text(json.dumps(store, indent=1), encoding="utf-8")


def save_turn(thread_id: str, messages: list[Message], status: str) -> None:
    store = load_store()
    thread = store["threads"].setdefault(
        thread_id, {"id": thread_id, "title": "Untitled", "createdAt": time.time() * 1000}
    )
    thread["messages"] = _messages_adapter.dump_python(messages, by_alias=True, mode="json")
    thread["status"] = status
    save_store(store)
    log("turn.saved", thread=thread_id, messages=len(messages), status=status)


app = FastAPI()


@app.get("/api/threads/get")
async def list_threads() -> dict[str, Any]:
    threads = load_store()["threads"].values()
    listed = [{k: t[k] for k in ("id", "title", "createdAt")} for t in threads]
    return {"threads": sorted(listed, key=lambda t: t["createdAt"], reverse=True)}


@app.post("/api/threads/create")
async def create_thread(request: Request) -> dict[str, Any]:
    body = await request.json()
    first = body["messages"][0]
    content = first.get("content")
    title = content[:60] if isinstance(content, str) else "New question"
    thread = {"id": str(uuid.uuid4()), "title": title, "createdAt": time.time() * 1000}
    store = load_store()
    store["threads"][thread["id"]] = {**thread, "messages": []}
    save_store(store)
    return thread


@app.get("/api/threads/get/{thread_id}")
async def get_messages(thread_id: str) -> list[dict[str, Any]]:
    STATS["message_loads"] += 1
    thread = load_store()["threads"].get(thread_id)
    if thread is None:
        raise HTTPException(404)
    # Reasoning messages split AgentInterface's turn grouping (groupIntoTurns treats only
    # assistant/tool as one turn), which reorders sections on replay. The UI never shows
    # them, so they are kept in storage for model history but not sent for display.
    shown = [m for m in thread["messages"] if m.get("role") != "reasoning"]
    log("thread.replay", thread=thread_id, messages=len(shown))
    return shown


@app.patch("/api/threads/update/{thread_id}")
async def update_thread(thread_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    store = load_store()
    thread = store["threads"].setdefault(thread_id, {"id": thread_id, "messages": []})
    thread.update({k: body[k] for k in ("title",) if k in body})
    save_store(store)
    return {k: thread.get(k) for k in ("id", "title", "createdAt")}


@app.delete("/api/threads/delete/{thread_id}")
async def delete_thread(thread_id: str) -> None:
    store = load_store()
    store["threads"].pop(thread_id, None)
    save_store(store)


@app.get("/api/stats")
async def stats() -> dict[str, int]:
    return STATS


# --------------------------------------------------------------------------------------------
# Runs


async def traced(body: AsyncIterable[Any], trace_path: Path, run_id: str) -> AsyncIterator[Any]:
    """Pass SSE chunks through unchanged, recording each AG-UI event with a timestamp."""
    start = time.monotonic()
    with trace_path.open("a", encoding="utf-8") as trace:
        try:
            async for chunk in body:
                text = chunk if isinstance(chunk, str) else bytes(chunk).decode()
                for line in text.splitlines():
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        ms = round((time.monotonic() - start) * 1000)
                        keep = ("type", "toolCallName", "toolCallId", "messageId", "message")
                        record = {"ms": ms, **{k: event[k] for k in keep if k in event}}
                        if "delta" in event:
                            record["delta"] = event["delta"][:40]
                        trace.write(json.dumps(record) + "\n")
                yield chunk
        except asyncio.CancelledError:
            trace.write(json.dumps({"ms": -1, "type": "CLIENT_DISCONNECTED"}) + "\n")
            log("stream.cancelled", run=run_id)
            raise
    log("stream.done", run=run_id)


@app.post("/api/chat")
async def chat(request: Request) -> Response:
    raw = await request.body()
    payload = json.loads(raw)
    run_id: str = payload.get("runId") or str(uuid.uuid4())
    thread_id: str = payload.get("threadId") or "unknown"
    incoming = _messages_adapter.validate_python(payload.get("messages", []))
    mode = request.query_params.get("mode", "model")
    trace_path = TRACE_DIR / f"trace-{mode}-{run_id}.jsonl"
    log("run.start", run=run_id, mode=mode, messages=len(incoming))

    if mode == "synthetic":
        STATS["synthetic_runs"] += 1
        variant = request.query_params.get("variant", "ok")
        events, script = await synthetic.run(variant, thread_id, run_id, SLOW_SECONDS)
        encoder = EventEncoder()

        async def body() -> AsyncIterator[str]:
            status = "partial"
            try:
                async for event in events:
                    yield encoder.encode(event)
                status = "complete" if variant != "crash" else "error"
            finally:
                save_turn(thread_id, [*incoming, *script.messages], status)

        stream = traced(body(), trace_path, run_id)
        return StreamingResponse(stream, media_type=encoder.get_content_type())

    STATS["model_runs"] += 1

    def on_complete(result: AgentRunResult[Any]) -> None:
        usage = result.usage()
        log(
            "run.usage",
            run=run_id,
            requests=usage.requests,
            input=usage.input_tokens,
            output=usage.output_tokens,
        )
        # all_messages() holds the earlier history too, so it is the whole replayable thread.
        save_turn(thread_id, AGUIAdapter.dump_messages(result.all_messages()), "complete")

    response = await AGUIAdapter[None, str].dispatch_request(
        request, agent=agent, on_complete=on_complete
    )
    if isinstance(response, StreamingResponse):
        response.body_iterator = traced(response.body_iterator, trace_path, run_id)
    return response


WEB_DIST = HERE.parent / "web" / "dist"
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

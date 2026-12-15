"""Spike 3: conversation storage, pins and projects behind the OpenUI Agent Interface.

The LLM transport is a stub (no model): each run streams one OpenUI card stamped with the run
number, scope and observation time, so replay versus re-run is visible and countable.

Scope (context + namespace) arrives as X-KS-Context / X-KS-Namespace headers set by the app's
own selector, never by the model. A thread is bound to the scope it was created in; a run whose
headers disagree with the thread's binding is rejected.

Run with:  ./run-server.ps1   (http://127.0.0.1:8003)
"""

import asyncio
import datetime as dt
import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ag_ui.core import (
    AssistantMessage,
    RunFinishedEvent,
    RunStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from ag_ui.encoder import EventEncoder
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from storage import Store

HERE = Path(__file__).parent
store = Store(Path(os.environ.get("KS_DB", HERE / "kubescryer-spike3.db")))

# The selectable scopes. In the real app these come from kubeconfig contexts and the
# namespaces the identity can list; here they are fixed.
CONTEXTS = {"kind-kubescryer": ["All", "shop", "platform"], "dev": ["All", "payments"]}
COUNTERS = {"llm_requests": 0, "message_loads": 0}

app = FastAPI()


def scope_from(request: Request) -> tuple[str, str]:
    context = request.headers.get("x-ks-context", "")
    namespace = request.headers.get("x-ks-namespace", "")
    if namespace not in CONTEXTS.get(context, []):
        raise HTTPException(400, f"Unknown scope {context!r}/{namespace!r}")
    return context, namespace


def public(thread: dict[str, Any]) -> dict[str, Any]:
    """The Thread shape AgentInterface expects (id, title, createdAt)."""
    return {"id": thread["id"], "title": thread["title"], "createdAt": thread["created_at"]}


# --- restStorage contract ------------------------------------------------------------------


@app.get("/api/threads/get")
async def list_threads() -> dict[str, Any]:
    return {"threads": [public(t) for t in store.list_threads()]}


@app.post("/api/threads/create")
async def create_thread(request: Request) -> dict[str, Any]:
    context, namespace = scope_from(request)
    body = await request.json()
    content = body["messages"][0].get("content")
    title = content[:60] if isinstance(content, str) else "New question"
    return public(store.create_thread(title, context, namespace))


@app.get("/api/threads/get/{thread_id}")
async def get_messages(thread_id: str) -> list[dict[str, Any]]:
    COUNTERS["message_loads"] += 1
    if store.get_thread(thread_id) is None:
        raise HTTPException(404)
    return store.get_messages(thread_id)


@app.patch("/api/threads/update/{thread_id}")
async def update_thread(thread_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    if "title" in body:
        store.rename_thread(thread_id, body["title"])
    thread = store.get_thread(thread_id)
    if thread is None:
        raise HTTPException(404)
    return public(thread)


@app.delete("/api/threads/delete/{thread_id}")
async def delete_thread(thread_id: str) -> None:
    store.delete_thread(thread_id)


# --- App-owned metadata: scope binding, projects, pins, runs -------------------------------


@app.get("/api/meta")
async def meta() -> dict[str, Any]:
    threads = {
        t["id"]: {
            "projectId": t["project_id"],
            "context": t["context"],
            "namespace": t["namespace"],
            "rerunOf": t["rerun_of"],
            "runs": store.runs_for(t["id"]),
        }
        for t in store.list_threads()
    }
    return {
        "contexts": CONTEXTS,
        "projects": store.list_projects(),
        "pins": store.list_pins(),
        "threads": threads,
    }


class NewProject(BaseModel):
    name: str


@app.post("/api/projects")
async def create_project(body: NewProject) -> dict[str, Any]:
    return store.create_project(body.name)


class Move(BaseModel):
    project_id: str | None


@app.post("/api/threads/{thread_id}/project")
async def move_thread(thread_id: str, body: Move) -> dict[str, str]:
    store.move_thread(thread_id, body.project_id)
    return {"ok": "moved"}


class Rerun(BaseModel):
    original_id: str


@app.post("/api/threads/{thread_id}/rerun-of")
async def mark_rerun(thread_id: str, body: Rerun) -> dict[str, str]:
    store.mark_rerun(thread_id, body.original_id)
    return {"ok": "marked"}


class NewPin(BaseModel):
    title: str
    prompt: str
    project_id: str | None = None


@app.post("/api/pins")
async def create_pin(body: NewPin) -> dict[str, Any]:
    return store.create_pin(body.title, body.prompt, body.project_id)


@app.get("/api/stats")
async def stats() -> dict[str, int]:
    return COUNTERS


# --- Stub LLM transport ----------------------------------------------------------------------


def stub_program(question: str, run_no: int, context: str, namespace: str, observed: str) -> str:
    q = question.replace('"', "'")[:80]
    return (
        "root = Card([h, body, prov])\n"
        f'h = CardHeader("Stub answer #{run_no}", "{q}")\n'
        f'body = TextContent("This is run number {run_no} of the stub transport.")\n'
        f'prov = TextContent("Observed at {observed} · context {context} · '
        f'namespace {namespace}", "small")\n'
    )


@app.post("/api/chat")
async def chat(request: Request) -> Response:
    context, namespace = scope_from(request)
    payload = json.loads(await request.body())
    thread = store.get_thread(payload["threadId"])
    if thread is None:
        raise HTTPException(404, "Unknown thread")
    if (thread["context"], thread["namespace"]) != (context, namespace):
        # The scope is bound to the thread: a different selection must start a new thread.
        raise HTTPException(
            409,
            f"Thread is bound to {thread['context']}/{thread['namespace']}, "
            f"not {context}/{namespace}. Start a new question to use a different scope.",
        )
    COUNTERS["llm_requests"] += 1
    run_no = COUNTERS["llm_requests"]
    run_id: str = payload.get("runId") or str(uuid.uuid4())
    store.start_run(run_id, thread)
    messages: list[dict[str, Any]] = payload["messages"]
    question = next(
        (m["content"] for m in reversed(messages) if m["role"] == "user"), "your question"
    )
    observed_at = time.time()
    observed = dt.datetime.fromtimestamp(observed_at, dt.UTC).strftime("%H:%M:%S UTC")
    program = stub_program(str(question), run_no, context, namespace, observed)
    encoder = EventEncoder()
    message_id = str(uuid.uuid4())

    async def body() -> AsyncIterator[str]:
        status = "partial"
        try:
            yield encoder.encode(RunStartedEvent(thread_id=thread["id"], run_id=run_id))
            yield encoder.encode(TextMessageStartEvent(message_id=message_id, role="assistant"))
            for i in range(0, len(program), 30):
                yield encoder.encode(
                    TextMessageContentEvent(message_id=message_id, delta=program[i : i + 30])
                )
                await asyncio.sleep(0.02)
            yield encoder.encode(TextMessageEndEvent(message_id=message_id))
            yield encoder.encode(RunFinishedEvent(thread_id=thread["id"], run_id=run_id))
            status = "complete"
        finally:
            answer = AssistantMessage(id=message_id, role="assistant", content=program)
            saved = [*messages, answer.model_dump(by_alias=True, exclude_none=True, mode="json")]
            store.replace_messages(thread["id"], saved)
            store.finish_run(run_id, status, observed_at)

    return StreamingResponse(body(), media_type=encoder.get_content_type())


WEB_DIST = HERE.parent / "web" / "dist"
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

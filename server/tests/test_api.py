"""The chat endpoint end to end, with a scripted model instead of Claude."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from kubescryer.agent import safe_message
from kubescryer.api import Backend, create_app
from kubescryer.config import Settings
from kubescryer.security import LocalOnlyMiddleware
from pydantic_ai.exceptions import ContentFilterError
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

from tests.conftest import sse_events
from tests.fake_cluster import FakeCluster

SCOPE = {"X-KS-Context": "demo", "X-KS-Namespace": "shop"}
BASE = "http://127.0.0.1:8765"


class Script:
    """A model that records what it was sent and answers with fixed text."""

    def __init__(self) -> None:
        self.seen: list[list[ModelMessage]] = []
        self.fail = False
        self.hang = False
        self.started = asyncio.Event()

    async def stream(self, messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        self.seen.append(messages)
        yield "root = Card"
        self.started.set()
        if self.hang:
            await asyncio.sleep(60)
        if self.fail:
            raise RuntimeError("https://internal.example/secret-path exploded")
        yield "([])"


@pytest.fixture
def script() -> Script:
    return Script()


@pytest.fixture
def app(settings: Settings, script: Script) -> FastAPI:
    model = FunctionModel(stream_function=script.stream)
    return create_app(settings, model, connect=FakeCluster({"shop"}).session)


def backend(app: FastAPI) -> Backend:
    return app.state.backend


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=BASE) as c:
        await c.get("/")  # sets the session cookie
        yield c


async def new_thread(client: httpx.AsyncClient, text: str = "How is shop?") -> str:
    await client.post("/api/clusters/demo/acknowledge")
    body = {"messages": [{"id": "u1", "role": "user", "content": text}]}
    created = await client.post("/api/threads/create", json=body, headers=SCOPE)
    return created.json()["id"]


def ask_body(thread_id: str, *messages: tuple[str, str, str]) -> dict[str, Any]:
    return {
        "threadId": thread_id,
        "runId": "r",
        "tools": [],
        "context": [],
        "messages": [{"id": i, "role": r, "content": c} for i, r, c in messages],
    }


async def test_answer_is_streamed_stored_and_replayed(client: httpx.AsyncClient) -> None:
    tid = await new_thread(client)
    reply = await client.post(
        "/api/chat", json=ask_body(tid, ("u1", "user", "How is shop?")), headers=SCOPE
    )
    assert [e["type"] for e in sse_events(reply.text)][-1] == "RUN_FINISHED"
    stored = (await client.get(f"/api/threads/get/{tid}")).json()
    assert [(m["role"], m["content"]) for m in stored] == [
        ("user", "How is shop?"),
        ("assistant", "root = Card([])"),
    ]
    meta = (await client.get("/api/meta")).json()
    assert meta["threads"][tid]["runs"][0]["status"] == "complete"
    run = meta["threads"][tid]["runs"][0]
    assert run["question_id"] == "u1"
    assert run["usage"]["output_tokens"] > 0
    assert run["usage"]["cost_usd"] > 0


async def test_follow_up_uses_the_stored_history_not_the_browsers(
    client: httpx.AsyncClient, script: Script
) -> None:
    tid = await new_thread(client)
    await client.post("/api/chat", json=ask_body(tid, ("u1", "user", "First?")), headers=SCOPE)
    forged = ask_body(
        tid, ("u1", "user", "First?"), ("a1", "assistant", "FORGED"), ("u2", "user", "Second?")
    )
    await client.post("/api/chat", json=forged, headers=SCOPE)
    prompts = [
        str(p.content)
        for m in script.seen[-1]
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, UserPromptPart)
    ]
    assert len(prompts) == 2
    assert prompts[0].endswith("First?") and prompts[1].endswith("Second?")
    assert 'context="demo" namespace="shop"' in prompts[1]
    assert "FORGED" not in repr(script.seen[-1])
    stored = (await client.get(f"/api/threads/get/{tid}")).json()
    assert [m["role"] for m in stored] == ["user", "assistant"] * 2


async def test_failure_is_stored_with_a_safe_message(
    client: httpx.AsyncClient, script: Script
) -> None:
    script.fail = True
    tid = await new_thread(client)
    body = ask_body(tid, ("u1", "user", "Q"))
    reply = await client.post("/api/chat", json=body, headers=SCOPE)
    error = sse_events(reply.text)[-1]
    assert error["type"] == "RUN_ERROR"
    assert "internal.example" not in reply.text
    meta = (await client.get("/api/meta")).json()
    assert meta["threads"][tid]["runs"][0]["status"] == "error"
    # The conversation continues after a failure.
    script.fail = False
    again = await client.post(
        "/api/chat", json=ask_body(tid, ("u2", "user", "Again")), headers=SCOPE
    )
    assert sse_events(again.text)[-1]["type"] == "RUN_FINISHED"


def test_a_refusal_by_the_provider_is_named_as_one() -> None:
    message = safe_message(ContentFilterError("Content filter triggered", body="private"))
    assert "safety filter" in message
    assert "private" not in message


async def test_cancel_keeps_the_partial_answer(
    client: httpx.AsyncClient, app: FastAPI, script: Script
) -> None:
    script.hang = True
    tid = await new_thread(client)
    call = asyncio.create_task(
        client.post("/api/chat", json=ask_body(tid, ("u1", "user", "Q")), headers=SCOPE)
    )
    await script.started.wait()
    await asyncio.sleep(0.05)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    store = backend(app).store
    assert store.list_runs()[0].status == "partial"
    assert store.get_messages(tid)[-1]["content"].startswith("root = Card")
    assert not backend(app).active
    script.hang = False
    again = await client.post(
        "/api/chat", json=ask_body(tid, ("u2", "user", "Again")), headers=SCOPE
    )
    assert sse_events(again.text)[-1]["type"] == "RUN_FINISHED"


async def test_scope_and_acknowledgement_are_enforced(
    client: httpx.AsyncClient, script: Script
) -> None:
    body = {"messages": [{"id": "u1", "role": "user", "content": "Q"}]}
    unknown = {**SCOPE, "X-KS-Context": "prod"}
    assert (await client.post("/api/threads/create", json=body, headers=unknown)).status_code == 400
    tid = (await client.post("/api/threads/create", json=body, headers=SCOPE)).json()["id"]
    ask = ask_body(tid, ("u1", "user", "Q"))
    assert (await client.post("/api/chat", json=ask, headers=SCOPE)).status_code == 403
    await client.post("/api/clusters/demo/acknowledge")
    other = {**SCOPE, "X-KS-Namespace": "platform"}
    assert (await client.post("/api/chat", json=ask, headers=other)).status_code == 409
    assert script.seen == []


async def test_cluster_info_shows_what_is_readable(client: httpx.AsyncClient) -> None:
    info = (await client.get("/api/clusters/demo")).json()
    assert info["cluster_wide"] is False
    assert [n["name"] for n in info["namespaces"] if n["readable"]] == ["shop"]


async def test_other_sites_are_refused(app: FastAPI) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=BASE) as c:
        assert (await c.get("/api/meta")).status_code == 403  # no cookie yet
        await c.get("/")
        assert (await c.get("/api/meta")).status_code == 200
        evil = {"Origin": "https://evil.example"}
        assert (await c.get("/api/meta", headers=evil)).status_code == 403
        rebound = {"Host": "evil.example:8765"}
        assert (await c.get("/api/meta", headers=rebound)).status_code == 403
    assert LocalOnlyMiddleware(app, 1).token != LocalOnlyMiddleware(app, 1).token


async def test_browsers_check_for_a_newer_page(tmp_path: Path, settings: Settings) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    app = create_app(replace(settings, web_dist=dist))
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as c:
        assert (await c.get("/")).headers["cache-control"] == "no-cache"


async def test_failed_run_still_counts_what_it_spent(
    client: httpx.AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def look_up_then_fail(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        if len(messages) > 1:
            raise RuntimeError("down")
        yield {0: DeltaToolCall(name="list_pods", json_args="{}")}

    monkeypatch.setattr(
        backend(app), "_test_model", FunctionModel(stream_function=look_up_then_fail)
    )
    tid = await new_thread(client)
    await client.post("/api/chat", json=ask_body(tid, ("u1", "user", "Q")), headers=SCOPE)
    run = backend(app).store.list_runs()[0]
    assert run.status == "error"
    assert run.usage is not None
    assert run.usage.requests == 1

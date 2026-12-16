"""The inspector end to end: what it shows is what was sent, and nothing else gets out.

The provider and the trace collector are servers or transports of our own, so both sides can be
compared. CANARY values stand for things that must not turn up where they do not belong.
"""

import asyncio
import json
import re
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from kubescryer.api import Backend, create_app
from kubescryer.config import Settings
from kubescryer.inspector.http import InspectedClient
from kubescryer.inspector.lookup import Lookup, current_lookup, note_mcp, note_read
from kubescryer.inspector.records import Limits
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.providers.anthropic import AnthropicProvider

from tests import test_inference
from tests.field_cluster import FieldCluster
from tests.test_api import BASE, SCOPE, ask_body, new_thread
from tests.test_inference import CASES, Upstream
from tests.test_outbound import GREEDY, Call, Provider, browser, database_bytes

CAPTURE = SCOPE | {"X-KS-Capture": "1"}
TOKEN = "CANARY-provider-token"
upstream = test_inference.upstream  # the fixture

type Json = dict[str, Any]
type Handler = Callable[[httpx2.Request], httpx2.Response]


@pytest.fixture(autouse=True)
def _environment(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    """Settings other programs leave behind. None of them may have any effect."""
    monkeypatch.setenv("MY_TOKEN", TOKEN)
    for name in ("ENDPOINT", "TRACES_ENDPOINT"):
        monkeypatch.setenv(f"OTEL_EXPORTER_OTLP_{name}", "http://127.0.0.1:1/CANARY-env")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=CANARY-env")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "deployment=CANARY-env")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "CANARY-env")


class Collector:
    """An OTLP receiver that keeps what arrives."""

    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.headers: list[str] = []
        collector = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"]))
                collector.bodies.append(body)
                collector.headers.append(str(self.headers))
                self.send_response(200)
                self.send_header("content-length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/traces"

    def spans(self) -> list[Any]:
        found: list[Any] = []
        for body in self.bodies:
            for resource in ExportTraceServiceRequest.FromString(body).resource_spans:
                assert [a.key for a in resource.resource.attributes] == ["service.name"]
                for scope in resource.scope_spans:
                    found += scope.spans
        return found


@pytest.fixture
def collector() -> Iterator[Collector]:
    collector = Collector()
    threading.Thread(target=collector.server.serve_forever, daemon=True).start()
    yield collector
    collector.server.shutdown()
    collector.server.server_close()


def model(handler: Handler, retries: int = 2) -> AnthropicModel:
    """The real Anthropic library, with our client, on top of a transport that plays the server."""
    http = InspectedClient(transport=httpx2.MockTransport(handler))
    provider = AnthropicProvider(api_key=TOKEN, http_client=http)
    provider.client.max_retries = retries
    return AnthropicModel("claude-sonnet-5", provider=provider)


def open_app(settings: Settings, handler: Handler, *, retries: int = 2, **change: Any) -> FastAPI:
    cluster = FieldCluster()
    cluster.reads_secrets = True
    settings = replace(settings, field_selection=True, **change)
    return create_app(settings, model(handler, retries), connect=cluster.session)


def backend(app: FastAPI) -> Backend:
    return app.state.backend


async def inspecting(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async for client in browser(app):
        on = await client.put("/api/settings/inspector", json={"on": True})
        assert on.status_code == 204
        yield client


async def ask(
    client: httpx.AsyncClient,
    tid: str,
    question: str = "Show pods",
    headers: dict[str, str] = CAPTURE,
    number: int = 1,
) -> str:
    body = ask_body(tid, (f"u{number}", "user", question))
    reply = await client.post("/api/chat", json=body, headers=headers)
    assert reply.status_code == 200, reply.text
    return reply.text


async def runs(client: httpx.AsyncClient, tid: str) -> list[Json]:
    reply = await client.get(f"/api/inspector/{tid}")
    assert reply.headers["cache-control"] == "no-store"
    return reply.json()


async def body_of(client: httpx.AsyncClient, tid: str, run: Json, number: int) -> Json:
    reply = await client.get(f"/api/inspector/{tid}/{run['run_id']}/requests/{number}")
    assert reply.headers["cache-control"] == "no-store"
    return reply.json()


# Fidelity --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("provider", "base", "path", "header", "value"), CASES)
async def test_every_provider_gets_exactly_what_is_shown(  # noqa: PLR0913, PLR0917
    settings: Settings,
    upstream: Upstream,
    provider: str,
    base: str,
    path: str,
    header: str,
    value: str,
) -> None:
    chosen = {
        "provider": provider,
        "endpoint": upstream.url + base,
        "token_env": "MY_TOKEN",
        "model": "vendor/some-model",
    }
    settings = replace(settings, field_selection=True)
    async for client in inspecting(create_app(settings, connect=FieldCluster().session)):
        await client.put("/api/inference", json=chosen)
        tid = await new_thread(client)
        await ask(client, tid)
        [run] = await runs(client, tid)
        assert upstream.paths == [path, path]
        assert upstream.headers[0][header] == value.replace("the-token", TOKEN)
        assert len(run["requests"]) == 2
        for request, sent in zip(run["requests"], upstream.bodies, strict=True):
            shown = await body_of(client, tid, run, request["number"])
            assert shown == {"state": "complete", "redacted": False, "text": sent}
            assert request["bytes"] == len(sent.encode())
            assert request["destination"] == upstream.url
            assert (request["outcome"], request["status"]) == ("answered", 200)
        # Each request belongs to its own model request in the trace.
        chats = [s["id"] for s in run["spans"] if s["name"] == "chat"]
        assert [r["span"] for r in run["requests"]] == chats
        assert run["totals"]["submitted_bytes"] == sum(len(b.encode()) for b in upstream.bodies)
        assert TOKEN not in json.dumps(run)


async def test_what_is_sent_does_not_depend_on_the_inspector(
    settings: Settings, upstream: Upstream
) -> None:
    chosen = {"provider": "anthropic", "endpoint": upstream.url, "token_env": "MY_TOKEN"}
    seen: list[list[str]] = []
    headers: list[list[str]] = []
    for on in (False, True):
        upstream.paths.clear()
        upstream.bodies.clear()
        upstream.headers.clear()
        app = create_app(replace(settings, field_selection=True), connect=FieldCluster().session)
        async for client in browser(app):
            await client.put("/api/settings/inspector", json={"on": on})
            await client.put("/api/inference", json=chosen | {"model": "m"})
            tid = await new_thread(client)
            await ask(client, tid)
            assert (await client.get(f"/api/inspector/{tid}")).status_code == (200 if on else 404)
        times = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"
        seen.append([re.sub(times, "T", b) for b in upstream.bodies])
        headers.append([",".join(sorted(h)) + h["user-agent"] for h in upstream.headers])
    assert seen[0] == seen[1]
    assert headers[0] == headers[1]


async def test_with_the_setting_off_nothing_is_collected(settings: Settings) -> None:
    provider = Provider([])
    app = open_app(settings, provider.handle)
    async for client in browser(app):
        tid = await new_thread(client)
        await ask(client, tid)  # even when the browser asks for a capture
        assert backend(app).inspector.of_thread(tid) == []
        assert backend(app)._tracing is None  # pyright: ignore[reportPrivateUsage]


async def test_a_follow_up_shows_the_repeated_history_and_counts_nothing_twice(
    settings: Settings,
) -> None:
    provider = Provider([("list_resources", {"kind": "Pod", "fields": ["spec.nodeName"]})])
    async for client in inspecting(open_app(settings, provider.handle)):
        tid = await new_thread(client)
        await ask(client, tid, "First question")
        await ask(client, tid, "Second question", number=2)
        first, second = await runs(client, tid)
        assert len(provider.sent) == 3
        again = await body_of(client, tid, second, 1)
        assert again["text"] == provider.sent[2]
        assert "First question" in again["text"]
        # The fake reports 1 token in and 1 out for every request.
        assert (first["totals"]["input_tokens"], first["totals"]["output_tokens"]) == (2, 2)
        assert (second["totals"]["input_tokens"], second["totals"]["output_tokens"]) == (1, 1)
        assert first["totals"]["tokens_complete"] is True
        [tool] = [s for s in first["spans"] if s["name"] == "execute_tool"]
        result = tool["attributes"]["kubescryer.payload.projected_bytes"]
        assert [r["tool_result_bytes"] for r in first["requests"]] == [0, result]
        assert [r["tool_result_bytes"] for r in second["requests"]] == [result]
        assert second["totals"]["read_bytes"] is None  # nothing was looked up: not zero, unknown
        assert second["totals"]["reduction"] is None


async def test_sizes_match_what_was_read_and_what_was_sent(settings: Settings) -> None:
    provider = Provider([("list_resources", {"kind": "Pod", "fields": ["spec.nodeName"]})])
    cluster = FieldCluster()
    read: list[int] = []
    plain = cluster.handle

    def counting(request: httpx.Request) -> httpx.Response:
        reply = plain(request)
        if request.url.path.endswith("/pods"):
            read.append(len(reply.content))
        return reply

    cluster.handle = counting
    app = create_app(
        replace(settings, field_selection=True), model(provider.handle), connect=cluster.session
    )
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid)
        [run] = await runs(client, tid)
        [content] = [
            block["content"]
            for message in json.loads(provider.sent[1])["messages"]
            for block in message["content"]
            if block["type"] == "tool_result"
        ]
        text = content if isinstance(content, str) else content[0]["text"]
        assert run["totals"]["read_bytes"] == sum(read) > 0
        assert run["totals"]["result_bytes"] == len(text.encode())
        assert run["totals"]["reduction"] == pytest.approx(1 - len(text.encode()) / sum(read))


# Privacy ---------------------------------------------------------------------------------------


async def test_without_a_capture_no_content_is_kept_or_exported(
    settings: Settings, tmp_path: Path, collector: Collector, capfd: pytest.CaptureFixture[str]
) -> None:
    invented: list[Call] = [("CANARY-invented-tool", {"x": "CANARY-argument"})]
    provider = Provider([*GREEDY, *invented])
    app = open_app(settings, provider.handle, otlp_endpoint=collector.url)
    question = "CANARY-question about OPEN-things"
    listed = ""
    run: Json = {}
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid, question, headers=SCOPE)
        [run] = await runs(client, tid)
        assert run["capture"] is False
        shown = await body_of(client, tid, run, 1)
        assert shown == {"state": "not_captured", "redacted": False, "text": None}
        listed = (await client.get(f"/api/inspector/{tid}")).text
        tools = [s for s in run["spans"] if s["name"] == "execute_tool"]
        decisions = {s["attributes"].get("kubescryer.policy.decision") for s in tools}
        assert {"allowed", "failed"} <= decisions
        kinds = {s["attributes"].get("kubescryer.resource.kind") for s in tools}
        assert {"Pod", "Secret", "custom"} <= kinds  # Widget is a custom kind
        backend(app).close()
    exported = b"".join(collector.bodies)
    # Cluster data that may go to the model, but not into a trace: an image, an environment value,
    # names of objects, fields, the namespace and the custom kind.
    content = ["CANARY", "OPEN-", "web:1.2", "web-1", "Widget", "spec.", "shop", "never shows"]
    for word in content:
        assert word not in listed, word
        assert word.encode() not in exported, word
    assert "OPEN-env" in provider.sent[-1]  # the check above would prove nothing otherwise
    assert "CANARY-" not in "".join(collector.headers)
    spans = collector.spans()
    assert len(spans) == len(run["spans"])
    assert all(not s.events and not s.links and not s.status.message for s in spans)
    assert {s.name for s in spans} >= {"invoke_agent", "chat claude-sonnet-5"}
    captured = capfd.readouterr()
    assert "CANARY-question" not in captured.err + captured.out
    assert b"CANARY-argument" in database_bytes(tmp_path)  # the conversation itself, as always


async def test_a_captured_body_is_only_where_it_was_asked_for(
    settings: Settings, tmp_path: Path, collector: Collector, capfd: pytest.CaptureFixture[str]
) -> None:
    provider = Provider(GREEDY)
    app = open_app(settings, provider.handle, otlp_endpoint=collector.url)
    stored = b""
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid, "Show all")
        [run] = await runs(client, tid)
        last = await body_of(client, tid, run, len(run["requests"]))
        assert last["text"] == provider.sent[-1]
        assert "OPEN-env" in last["text"]  # allowed by RBAC, so it was sent, so it is shown
        assert "CANARY-" not in last["text"]  # Secret values never got this far
        assert "OPEN-env" not in json.dumps(run)
        stored = database_bytes(tmp_path)
        backend(app).close()
    assert b"cache_control" not in stored  # the conversation is stored, the requests are not
    assert "cache_control" in provider.sent[-1]
    assert b"OPEN-" not in b"".join(collector.bodies)
    captured = capfd.readouterr()
    assert "OPEN-env" not in captured.err + captured.out


async def test_our_own_tokens_are_taken_out_of_the_copy(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, upstream: Upstream
) -> None:
    chosen = {"provider": "anthropic", "endpoint": upstream.url, "token_env": "MY_TOKEN"}
    app = create_app(replace(settings, field_selection=True), connect=FieldCluster().session)
    async for client in inspecting(app):
        await client.put("/api/inference", json=chosen | {"model": "m"})
        tid = await new_thread(client)
        await ask(client, tid, f"Is {TOKEN} still valid?")
        [run] = await runs(client, tid)
        shown = await body_of(client, tid, run, 1)
        assert TOKEN in upstream.bodies[0]
        assert shown["redacted"] is True
        assert shown["text"] == upstream.bodies[0].replace(TOKEN, "[redacted]")


async def test_nothing_is_exported_without_an_address(
    settings: Settings, collector: Collector
) -> None:
    app = open_app(settings, Provider([]).handle)
    async for client in inspecting(app):
        await ask(client, await new_thread(client))
        backend(app).close()
    app = open_app(settings, Provider([]).handle, otlp_endpoint=collector.url)
    async for client in browser(app):  # and not with the inspector off either
        await client.put("/api/settings/inspector", json={"on": False})
        await ask(client, await new_thread(client))
        backend(app).close()
    assert collector.bodies == []


# Failures --------------------------------------------------------------------------------------


async def test_retries_are_separate_attempts_of_one_model_request(
    settings: Settings, collector: Collector
) -> None:
    provider = Provider([])
    sent: list[str] = []

    def flaky(request: httpx2.Request) -> httpx2.Response:
        sent.append(request.content.decode())
        if len(sent) == 1:
            error = {"type": "error", "error": {"type": "api_error", "message": "CANARY-error"}}
            return httpx2.Response(529, json=error, headers={"retry-after-ms": "1"})
        if len(sent) == 2:
            raise httpx2.ConnectError("CANARY-unreachable")
        return provider.handle(request)

    app = open_app(settings, flaky, otlp_endpoint=collector.url)
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid)
        [run] = await runs(client, tid)
        found = [(r["attempt"], r["outcome"], r["status"]) for r in run["requests"]]
        assert found == [(1, "refused", 529), (2, "failed", None), (3, "answered", 200)]
        assert len({r["span"] for r in run["requests"]}) == 1
        for request, body in zip(run["requests"], sent, strict=True):
            assert (await body_of(client, tid, run, request["number"]))["text"] == body
        assert run["totals"]["model_requests"] == 1
        assert run["totals"]["submitted_bytes"] == sum(len(b.encode()) for b in sent)
        assert "CANARY" not in json.dumps(run)
        backend(app).close()
    assert b"CANARY" not in b"".join(collector.bodies)


async def test_a_failed_answer_is_not_passed_off_as_complete(
    settings: Settings, collector: Collector
) -> None:
    def broken(_request: httpx2.Request) -> httpx2.Response:
        error = {"type": "error", "error": {"type": "invalid_request", "message": "CANARY-error"}}
        return httpx2.Response(400, json=error)

    app = open_app(settings, broken, otlp_endpoint=collector.url)
    async for client in inspecting(app):
        tid = await new_thread(client)
        assert "RUN_ERROR" in await ask(client, tid)
        [run] = await runs(client, tid)
        assert run["requests"][0]["outcome"] == "refused"
        assert run["totals"]["input_tokens"] is None
        assert run["totals"]["tokens_complete"] is False
        assert all(s["failed"] for s in run["spans"])
        assert "CANARY" not in json.dumps(run)
        backend(app).close()
    assert collector.spans()
    assert b"CANARY" not in b"".join(collector.bodies)


class Hanging(httpx2.AsyncByteStream):
    """The start of an answer, and then nothing."""

    def __init__(self, text: str, started: asyncio.Event) -> None:
        self.text = text
        self.started = started

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.text.encode()
        self.started.set()
        await asyncio.sleep(60)

    async def aclose(self) -> None:
        pass


async def test_a_cancelled_answer_is_marked(settings: Settings) -> None:
    started = asyncio.Event()

    def hang(request: httpx2.Request) -> httpx2.Response:
        whole = Provider([]).handle(request).text
        start = whole[: whole.index("event: content_block_stop")]
        stream = Hanging(start, started)
        return httpx2.Response(200, stream=stream, headers={"content-type": "text/event-stream"})

    async for client in inspecting(open_app(settings, hang)):
        tid = await new_thread(client)
        asking = asyncio.create_task(ask(client, tid))
        await asyncio.wait_for(started.wait(), 10)
        [live] = await runs(client, tid)  # it can be watched while it runs
        assert live["ended_at"] is None
        assert live["requests"][0]["outcome"] == "answering"
        asking.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asking
        [run] = await runs(client, tid)
        assert run["ended_at"]
        assert run["requests"][0]["outcome"] in {"cancelled", "unknown"}
        assert run["totals"]["tokens_complete"] is False


async def test_an_unreadable_request_is_sent_all_the_same(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_self: object) -> None:
        raise RuntimeError("CANARY-inspector-bug")

    monkeypatch.setattr("kubescryer.inspector.http.get_current_span", fail)
    provider = Provider([])
    async for client in inspecting(open_app(settings, provider.handle)):
        tid = await new_thread(client)
        assert "RUN_FINISHED" in await ask(client, tid)
        [run] = await runs(client, tid)
        assert len(provider.sent) == 1
        assert run["requests"] == []
        assert run["incomplete"] == ["A request to the model could not be inspected"]


# Keeping and forgetting ------------------------------------------------------------------------


async def test_a_large_body_is_cut_and_says_so(settings: Settings) -> None:
    provider = Provider([])
    app = open_app(settings, provider.handle, inspector_limits=Limits(body_bytes=1000))
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid)
        [run] = await runs(client, tid)
        shown = await body_of(client, tid, run, 1)
        assert shown["state"] == "partial"
        assert shown["text"] == provider.sent[0][:1000]
        assert run["requests"][0]["bytes"] == len(provider.sent[0].encode())


async def test_old_bodies_make_room_for_new_ones(settings: Settings) -> None:
    limits = Limits(body_bytes=1000, total_bytes=1500)
    app = open_app(settings, Provider([]).handle, inspector_limits=limits)
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid)
        await ask(client, tid, number=2)
        first, second = await runs(client, tid)
        assert (await body_of(client, tid, first, 1))["state"] == "evicted"
        assert (await body_of(client, tid, first, 1))["text"] is None
        assert (await body_of(client, tid, second, 1))["state"] == "partial"


async def test_bodies_expire_even_when_nobody_looks(settings: Settings) -> None:
    limits = Limits(seconds_after_run=0.2)
    app = open_app(settings, Provider([]).handle, inspector_limits=limits)
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid)
        [recorder] = backend(app).inspector._runs.values()  # pyright: ignore[reportPrivateUsage]
        assert recorder.bodies
        await asyncio.sleep(0.6)
        assert not recorder.bodies
        [run] = await runs(client, tid)  # the numbers stay
        assert run["requests"][0]["body"] == "expired"
        assert run["requests"][0]["bytes"] > 0


async def test_bodies_can_be_cleared_and_go_with_the_setting_the_chat_and_the_app(
    settings: Settings,
) -> None:
    app = open_app(settings, Provider([]).handle)
    inspector = backend(app).inspector

    def held() -> int:
        return sum(len(r.bodies) for r in inspector._runs.values())  # pyright: ignore[reportPrivateUsage]

    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid)
        [run] = await runs(client, tid)
        other = await new_thread(client)
        wrong = await client.get(f"/api/inspector/{other}/{run['run_id']}/requests/1")
        assert wrong.status_code == 404  # only together with its own conversation
        assert held() == 1
        await client.delete(f"/api/inspector/{tid}/{run['run_id']}/bodies")
        assert held() == 0
        assert (await body_of(client, tid, run, 1))["state"] == "cleared"

        await ask(client, tid, number=2)
        await client.delete("/api/inspector", params={"keep_context": "demo"})
        assert held() == 1
        await client.delete("/api/inspector", params={"keep_context": "another"})
        assert held() == 0

        await ask(client, tid, number=3)
        await client.delete(f"/api/threads/delete/{tid}")
        assert held() == 0
        assert await runs(client, tid) == []

        await ask(client, other)
        await client.put("/api/settings/inspector", json={"on": False})
        assert held() == 0
        await client.put("/api/settings/inspector", json={"on": True})
        assert await runs(client, other) == []

        await ask(client, other, number=2)
        assert held() == 1
        backend(app).close()
        assert held() == 0


async def test_another_page_or_program_without_the_cookie_gets_nothing(settings: Settings) -> None:
    app = open_app(settings, Provider([]).handle)
    async for client in inspecting(app):
        tid = await new_thread(client)
        await ask(client, tid)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=BASE) as other:
            assert (await other.get(f"/api/inspector/{tid}")).status_code == 403
        evil = {"Origin": "http://evil.example"}
        assert (await client.get(f"/api/inspector/{tid}", headers=evil)).status_code == 403


async def test_questions_at_the_same_time_stay_apart(settings: Settings) -> None:
    class Slow(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            await asyncio.sleep(0.05)
            first = b"tool_result" not in request.content
            call = ("list_resources", {"kind": "Pod", "fields": ["spec.nodeName"]})
            return Provider([call] if first else []).handle(request)

    http = InspectedClient(transport=Slow())
    shared = AnthropicModel(
        "claude-sonnet-5", provider=AnthropicProvider(api_key=TOKEN, http_client=http)
    )
    app = create_app(replace(settings, field_selection=True), shared, FieldCluster().session)
    async for client in inspecting(app):
        tids = [await new_thread(client) for _ in range(5)]
        questions = [f"question-{i}-" for i in range(5)]
        # Every other one is captured.
        headers = [CAPTURE if i % 2 == 0 else SCOPE for i in range(5)]
        asking = zip(tids, questions, headers, strict=True)
        await asyncio.gather(*(ask(client, t, q, h) for t, q, h in asking))
        for i, (tid, question) in enumerate(zip(tids, questions, strict=True)):
            [run] = await runs(client, tid)
            assert len(run["requests"]) == 2
            assert sorted(s["name"] for s in run["spans"]) == [
                "chat",
                "chat",
                "execute_tool",
                "invoke_agent",
            ]
            for number in (1, 2):
                text = (await body_of(client, tid, run, number))["text"]
                if i % 2:
                    assert text is None
                else:
                    assert [q for q in questions if q in text] == [question]


async def test_the_first_visual_comes_from_the_browser(settings: Settings) -> None:
    async for client in inspecting(open_app(settings, Provider([]).handle)):
        tid = await new_thread(client)
        await ask(client, tid)
        url = f"/api/inspector/{tid}/first-visual"
        assert (await client.post(url, json={"ms": -1})).status_code == 422
        for ms in (1200, 5000):  # the first one counts
            assert (await client.post(url, json={"ms": ms})).status_code == 204
        [run] = await runs(client, tid)
        assert run["first_visual_ms"] == 1200


def test_what_the_mcp_server_read_has_a_size_but_no_count() -> None:
    tracer = TracerProvider().get_tracer("test")
    for read_through_mcp in (False, True):
        token = current_lookup.set(lookup := Lookup())
        try:
            note_read("/api/v1/namespaces/shop/pods", 100, 0)
            if read_through_mcp:
                note_mcp("NAME  READY")
        finally:
            current_lookup.reset(token)
        span = tracer.start_span("execute_tool")
        lookup.record(span, "result")
        assert isinstance(span, ReadableSpan)
        found = span.attributes or {}
        assert found["kubescryer.payload.original_bytes"] == 100 + 13 * read_through_mcp
        # An empty list counts as 0. What was not counted is left out, not shown as 0.
        assert found.get("kubescryer.resource.count") == (None if read_through_mcp else 0)

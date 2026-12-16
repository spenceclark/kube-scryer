"""The provider, endpoint, token variable and model the user chose are the ones really used.

Each provider's real client talks to a server on this machine that answers in that provider's own
format: first a tool call, then a program.
"""

import json
import threading
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx2
import pytest
from kubescryer.api import create_app
from kubescryer.config import Settings
from kubescryer.inference import PRESETS, Inference
from kubescryer.storage import Store
from pydantic import ValidationError
from pydantic_ai.models.openai import OpenAIResponsesModel

from tests.conftest import sse_events
from tests.field_cluster import FieldCluster
from tests.test_api import SCOPE, ask_body, new_thread
from tests.test_outbound import Provider, browser, database_bytes

PROGRAM = "root = Card([])"
TOOL = "list_resources"
ARGUMENTS = {"kind": "Pod", "fields": ["spec.containers[].image"]}


def chat_completions(turn: int) -> list[dict[str, Any]]:
    call = {
        "index": 0,
        "id": "t0",
        "type": "function",
        "function": {"name": TOOL, "arguments": json.dumps(ARGUMENTS)},
    }
    delta = {"role": "assistant"} | ({"content": PROGRAM} if turn else {"tool_calls": [call]})
    base = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m"}
    stop = "stop" if turn else "tool_calls"
    return [
        base | {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
        base | {"choices": [{"index": 0, "delta": {}, "finish_reason": stop}]},
    ]


def gemini(turn: int) -> list[dict[str, Any]]:
    part = {"text": PROGRAM} if turn else {"functionCall": {"name": TOOL, "args": ARGUMENTS}}
    content = {"role": "model", "parts": [part]}
    return [{"candidates": [{"content": content, "finishReason": "STOP"}]}]


class Upstream:
    """Records what arrives, and answers it."""

    def __init__(self) -> None:
        self.paths: list[str] = []
        self.headers: list[dict[str, str]] = []
        self.bodies: list[str] = []
        self.status = 200
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"])).decode()
                upstream.paths.append(self.path)
                upstream.headers.append({k.lower(): v for k, v in self.headers.items()})
                upstream.bodies.append(body)
                reply = upstream.answer().encode()
                self.send_response(upstream.status)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self) -> str:
        if self.status != 200:
            return "{}"
        turn = len(self.paths) - 1
        if "messages" in self.paths[-1]:
            script = Provider([(TOOL, ARGUMENTS)])
            script.sent = [""] * turn
            return script.handle(httpx2.Request("POST", self.url)).text
        chunks = gemini(turn) if "Generate" in self.paths[-1] else chat_completions(turn)
        return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)


@pytest.fixture
def upstream() -> Iterator[Upstream]:
    upstream = Upstream()
    threading.Thread(target=upstream.server.serve_forever, daemon=True).start()
    yield upstream
    upstream.server.shutdown()
    upstream.server.server_close()


@pytest.fixture(autouse=True)
def _environment(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    """Every variable a client library would pick up by itself holds a token that must not leak."""
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "OLLAMA_API_KEY",
    ):
        monkeypatch.setenv(name, f"STRAY-{name}")
    monkeypatch.setenv("MY_TOKEN", "the-token")


CASES = [
    ("anthropic", "", "/v1/messages", "authorization", "Bearer the-token"),
    ("openai", "/v1", "/v1/chat/completions", "authorization", "Bearer the-token"),
    (
        "google",
        "",
        "/v1beta/models/vendor/some-model:streamGenerateContent?alt=sse",
        "x-goog-api-key",
        "the-token",
    ),
    ("openrouter", "/api/v1", "/api/v1/chat/completions", "authorization", "Bearer the-token"),
    ("ollama", "/v1", "/v1/chat/completions", "authorization", "Bearer the-token"),
]


@pytest.mark.parametrize("token_env", ["MY_TOKEN", ""])
@pytest.mark.parametrize(("provider", "base", "path", "header", "value"), CASES)
async def test_a_question_goes_to_the_chosen_endpoint_with_the_chosen_token(  # noqa: PLR0913, PLR0917
    settings: Settings,
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    upstream: Upstream,
    provider: str,
    base: str,
    path: str,
    header: str,
    value: str,
    token_env: str,
) -> None:
    chosen = {
        "provider": provider,
        "endpoint": upstream.url + base,
        "token_env": token_env,
        "model": "vendor/some-model",
    }
    label = f"{provider}:vendor/some-model at {upstream.url}{base}"
    settings = replace(settings, field_selection=True)  # its tools work on the fake cluster
    async for client in browser(create_app(settings, connect=FieldCluster().session)):
        assert (await client.put("/api/inference", json=chosen)).status_code == 204
        tid = await new_thread(client)
        ask = ask_body(tid, ("u1", "user", "Show pods"))
        reply = await client.post("/api/chat", json=ask, headers=SCOPE)
        events = sse_events(reply.text)
        assert events[-1]["type"] == "RUN_FINISHED", events[-1]
        assert PROGRAM in "".join(e.get("delta", "") for e in events)
        meta = (await client.get("/api/meta")).json()
        assert meta["model"] == label
        assert meta["inference"] == chosen | {"token_found": True}
        assert meta["threads"][tid]["runs"][0]["model"] == label
    assert upstream.paths == [path, path]
    assert "web:1.2" in upstream.bodies[1]  # the tool's result went back to the model
    assert "some-model" in upstream.bodies[0] + path
    expected = value if token_env else value.replace("the-token", "not-set")
    for headers in upstream.headers:
        assert headers[header] == expected
        assert "STRAY" not in str(headers)
    assert b"the-token" not in database_bytes(tmp_path)
    captured = capfd.readouterr()
    assert "the-token" not in captured.err + captured.out


async def test_each_model_and_endpoint_needs_its_own_consent(
    settings: Settings, upstream: Upstream
) -> None:
    chosen = {"provider": "ollama", "endpoint": f"{upstream.url}/v1", "token_env": ""}
    async for client in browser(create_app(settings, connect=FieldCluster().session)):
        tid = await new_thread(client)
        await client.put("/api/inference", json=chosen | {"model": "a"})
        ask = ask_body(tid, ("u1", "user", "Q"))
        assert (await client.post("/api/chat", json=ask, headers=SCOPE)).status_code == 403
        shown = {"model": (await client.get("/api/meta")).json()["model"]}
        await client.put("/api/inference", json=chosen | {"model": "b"})
        late = await client.post("/api/clusters/demo/acknowledge", json=shown)
        assert late.status_code == 409  # agreed to a, but b would get the data
    assert upstream.paths == []


async def test_a_missing_token_is_named_and_nothing_is_sent(
    settings: Settings, upstream: Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    chosen = {"provider": "openai", "endpoint": upstream.url, "token_env": "KS_NO_SUCH_TOKEN"}
    async for client in browser(create_app(settings, connect=FieldCluster().session)):
        await client.put("/api/inference", json=chosen | {"model": "m"})
        assert (await client.get("/api/meta")).json()["inference"]["token_found"] is False
        tid = await new_thread(client)
        ask = ask_body(tid, ("u1", "user", "Q"))
        refused = await client.post("/api/chat", json=ask, headers=SCOPE)
        assert refused.status_code == 400
        assert "KS_NO_SUCH_TOKEN is not set" in refused.json()["detail"]
        assert upstream.paths == []
        monkeypatch.setenv("KS_NO_SUCH_TOKEN", "now")  # found without a restart
        assert (await client.post("/api/chat", json=ask, headers=SCOPE)).status_code == 200
        assert upstream.headers[0]["authorization"] == "Bearer now"


@pytest.mark.parametrize(
    ("status", "message"), [(404, "does not know this model"), (401, "rejected the API key")]
)
async def test_provider_errors_say_what_to_change(
    settings: Settings, upstream: Upstream, status: int, message: str
) -> None:
    upstream.status = status
    chosen = {"provider": "ollama", "endpoint": upstream.url, "token_env": "", "model": "m"}
    async for client in browser(create_app(settings, connect=FieldCluster().session)):
        await client.put("/api/inference", json=chosen)
        tid = await new_thread(client)
        ask = ask_body(tid, ("u1", "user", "Q"))
        reply = await client.post("/api/chat", json=ask, headers=SCOPE)
        assert message in sse_events(reply.text)[-1]["message"]


async def test_an_endpoint_that_does_not_answer_says_so(settings: Settings) -> None:
    chosen = {"provider": "ollama", "endpoint": "http://127.0.0.1:1/v1", "token_env": ""}
    async for client in browser(create_app(settings, connect=FieldCluster().session)):
        await client.put("/api/inference", json=chosen | {"model": "m"})
        tid = await new_thread(client)
        ask = ask_body(tid, ("u1", "user", "Q"))
        reply = await client.post("/api/chat", json=ask, headers=SCOPE)
        assert "could not be reached" in sse_events(reply.text)[-1]["message"]


async def test_bad_choices_are_refused_without_repeating_them(settings: Settings) -> None:
    good = {
        "provider": "openai",
        "endpoint": "https://api.openai.com/v1",
        "token_env": "MY_TOKEN",
        "model": "m",
    }
    bad = [
        {"endpoint": "file:///etc/passwd"},
        {"endpoint": "https://user:CANARY@host/v1"},
        {"endpoint": "https://host/v1?key=CANARY"},
        {"endpoint": ""},
        {"token_env": "sk-CANARY-123"},
        {"token_env": ""},  # OpenAI itself always needs one
        {"model": "  "},
        {"provider": "CANARY"},
        {"provider": "openrouter"},  # whose model names have a vendor
    ]
    async for client in browser(create_app(settings)):
        for change in bad:
            refused = await client.put("/api/inference", json=good | change)
            assert refused.status_code == 400, change
            assert refused.json()["detail"]
            assert "CANARY" not in refused.text
        assert (await client.get("/api/meta")).json()["model"] == settings.model


def test_the_choice_survives_a_restart_and_wins_over_the_default(tmp_path: Path) -> None:
    chosen = Inference.parse("google:g")
    Store(tmp_path / "a.db").set_inference(chosen)
    assert Store(tmp_path / "a.db").inference() == chosen


def test_presets_are_valid_and_openai_itself_uses_the_responses_api() -> None:
    for preset in PRESETS:
        chosen = Inference.parse(f"{preset.provider}:vendor/model:tag")
        assert chosen.label == f"{preset.provider}:vendor/model:tag"
        chosen.build()
    assert isinstance(Inference.parse("openai:m").build(), OpenAIResponsesModel)
    with pytest.raises((ValueError, ValidationError)):
        Inference.parse("nobody:m")

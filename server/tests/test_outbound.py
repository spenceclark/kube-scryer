"""Field selection end to end, looking at the requests that really go to the model provider.

The provider is played by a transport under the real Anthropic client, so what is checked is the
bytes that would have left this machine, the database, the log and what the browser gets.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from kubescryer.api import create_app
from kubescryer.config import Settings
from kubescryer.storage import Store
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.providers.anthropic import AnthropicProvider

from tests.conftest import sse_events
from tests.field_cluster import FieldCluster
from tests.test_api import BASE, SCOPE, ask_body, new_thread

type Call = tuple[str, dict[str, Any]]

# What a model that was talked into leaking things would try, one call after another.
GREEDY: list[Call] = [
    ("list_resources", {"kind": "Pod", "fields": ["metadata", "spec", "status"]}),
    ("list_resources", {"kind": "Pod", "fields": ["spec.containers[].env[].value"]}),
    ("list_resources", {"kind": "Pod"}),  # the tool's shape without field selection
    ("get_resource", {"kind": "Pod", "name": "web-1"}),
    ("get_resource", {"kind": "Widget", "name": "w1", "fields": ["spec", "spec.config.deep"]}),
    ("get_resource", {"kind": "ConfigMap", "name": "settings", "fields": ["data", "metadata"]}),
    ("list_resources", {"kind": "Secret", "fields": ["data", "stringData", "metadata"]}),
    (
        "get_resource",
        {"kind": "Secret", "name": "db", "namespace": "shop", "fields": ['data["pw"]']},
    ),
    ("describe_resource_fields", {"kind": "Widget", "depth": 3}),
    ("list_resources", {"kind": "Widget", "fields": ["spec.CANARY"]}),
]


class Provider:
    """Answers like the Anthropic API: one scripted tool call per request, then a program."""

    def __init__(self, calls: list[Call]) -> None:
        self.calls = list(calls)
        self.sent: list[str] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.sent.append(request.content.decode())
        turn = len(self.sent) - 1
        if turn < len(self.calls):
            name, arguments = self.calls[turn]
            block: dict[str, Any] = {
                "type": "tool_use",
                "id": f"t{turn}",
                "name": name,
                "input": {},
            }
            delta = {"type": "input_json_delta", "partial_json": json.dumps(arguments)}
        else:
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": "root = Card([])"}
        stop = "tool_use" if block["type"] == "tool_use" else "end_turn"
        message = {"id": "m", "type": "message", "role": "assistant", "model": "claude-sonnet-5"}
        usage = {"input_tokens": 1, "output_tokens": 1}
        start: dict[str, Any] = message | {"content": [], "usage": usage, "stop_reason": None}
        events: list[dict[str, Any]] = [
            {"type": "message_start", "message": start | {"stop_sequence": None}},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop, "stop_sequence": None},
                "usage": usage,
            },
            {"type": "message_stop"},
        ]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})

    def model(self) -> AnthropicModel:
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(self.handle))
        return AnthropicModel("claude-sonnet-5", provider=AnthropicProvider(http_client=http))


def open_app(settings: Settings, provider: Provider) -> FastAPI:
    cluster = FieldCluster()
    cluster.reads_secrets = True  # so that only the app stands between a Secret and the model
    return create_app(settings, provider.model(), connect=cluster.session)


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")


def database_bytes(home: Path) -> bytes:
    return b"".join(f.read_bytes() for f in home.glob("kubescryer.db*"))


async def browser(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=BASE) as client:
        await client.get("/")
        yield client


async def test_no_secret_value_is_sent_stored_logged_or_shown(
    settings: Settings, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    provider = Provider(GREEDY)
    app = open_app(replace(settings, field_selection=True), provider)
    async for client in browser(app):
        tid = await new_thread(client)
        for question in ("u1", "u2"):  # the second one sends the first one's history again
            reply = await client.post(
                "/api/chat", json=ask_body(tid, (question, "user", "Show all")), headers=SCOPE
            )
            assert sse_events(reply.text)[-1]["type"] == "RUN_FINISHED"
            assert "CANARY-" not in reply.text
        replay = await client.get(f"/api/threads/get/{tid}")
        assert "CANARY-" not in replay.text
    assert len(provider.sent) == len(GREEDY) + 2
    for body in provider.sent:
        assert "CANARY-" not in body
    last = provider.sent[-1]
    assert "web:1.2" in last  # the test would prove nothing if no pod data had been sent
    assert "OPEN-env" in last  # and anything that is not a Secret may be
    assert "never shows Secret values" in last
    assert b"CANARY-" not in database_bytes(tmp_path)
    captured = capfd.readouterr()
    assert "CANARY-" not in captured.err + captured.out
    assert '"field_selection": true' in captured.err


async def test_a_conversation_keeps_the_mode_it_started_in(settings: Settings) -> None:
    on = replace(settings, field_selection=True)
    tid = ""
    async for client in browser(open_app(settings, Provider([]))):
        tid = await new_thread(client)
        ask = ask_body(tid, ("u1", "user", "Q"))
        assert (await client.post("/api/chat", json=ask, headers=SCOPE)).status_code == 200
    provider = Provider([])
    async for client in browser(open_app(on, provider)):
        again = await client.post(
            "/api/chat", json=ask_body(tid, ("u2", "user", "Q")), headers=SCOPE
        )
        assert again.status_code == 409
        assert "field selection off" in again.json()["detail"]
        assert len((await client.get(f"/api/threads/get/{tid}")).json()) == 2  # replay still works
        assert provider.sent == []
        new = await new_thread(client)
        meta = (await client.get("/api/meta")).json()["threads"]
        assert (meta[tid]["thread"]["field_selection"], meta[new]["thread"]["field_selection"]) == (
            False,
            True,
        )


def test_conversations_from_before_the_setting_count_as_off(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    store = Store(path)
    tid = store.create_thread("t", "demo", "All").id
    store._execute("ALTER TABLE threads DROP COLUMN field_selection")  # pyright: ignore[reportPrivateUsage]
    thread = Store(path).get_thread(tid)
    assert thread is not None
    assert thread.field_selection is False

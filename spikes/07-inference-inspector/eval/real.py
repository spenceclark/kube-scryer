"""Real questions to a real provider, with capture on. This costs money and needs a cluster.

    uv run --project server python spikes/07-inference-inspector/eval/real.py \\
        PROVIDER:MODEL KUBECONFIG LOCAL_FOLDER

A second recorder sits below the inspector, where the HTTP library writes to the network, and what
it saw is compared with what the inspector shows. Only sizes, counts and verdicts go to
evidence/real.json. The answers, and a copy of the kubeconfig, stay in LOCAL_FOLDER: delete it
afterwards. The app keeps running on port 8899 until you stop this, to look at the panel.
"""

import asyncio
import json
import shutil
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, ClassVar, override

import httpx
import httpx2
import uvicorn
from bench import OUT, PORT
from kubescryer.api import create_app
from kubescryer.config import Settings
from kubescryer.inference import Inference
from kubescryer.storage import Store
from tests.test_api import ask_body

type Json = dict[str, Any]

# Namespace, field selection, and the questions of one chat.
CHATS: list[tuple[str, bool, list[str]]] = [
    ("All", False, ["Give me an overview of pod health. Which deployments are short of replicas?"]),
    (
        "chaos",
        False,
        [
            "Show the pods of crashloop and the last log lines before it crashed.",
            "And why does the flaky deployment keep restarting?",
        ],
    ),
    ("shop", False, ["Compare CPU and memory requests, limits and usage by workload."]),
    ("shop", False, ["How did memory use in this namespace change over the last 3 hours?"]),
    ("chaos", False, ["Why is each failing deployment failing? Give the root cause of each one."]),
    ("All", False, ["Does every Ingress in the cluster route to a Service that exists?"]),
    ("shop", False, ["Why is checkoutservice down?"]),
    ("All", True, ["Which container images run in each namespace?"]),
]


class Wire(httpx2.AsyncByteStream):
    """One request as the HTTP library got it for sending, and the raw answer to it."""

    seen: ClassVar[list[Wire]] = []

    def __init__(self, request: httpx2.Request, response: httpx2.Response) -> None:
        self.url = str(request.url)
        self.sent = request.content
        self.header_names = sorted(request.headers)
        self.response = response
        self.stream = response.stream
        self.raw = b""
        self.seen.append(self)

    @override
    async def __aiter__(self) -> AsyncIterator[bytes]:
        assert isinstance(self.stream, httpx2.AsyncByteStream)
        async for chunk in self.stream:
            self.raw += chunk
            yield chunk

    @override
    async def aclose(self) -> None:
        await self.stream.aclose()  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType]

    def events(self) -> list[Json]:
        headers = {"content-encoding": self.response.headers.get("content-encoding", "identity")}
        text = httpx2.Response(200, headers=headers, content=self.raw).text
        lines = [line[6:] for line in text.splitlines() if line.startswith("data: {")]
        return [json.loads(line) for line in lines]


def record_the_wire() -> None:
    send = httpx2.AsyncHTTPTransport.handle_async_request

    async def recorded(self: httpx2.AsyncHTTPTransport, request: httpx2.Request) -> httpx2.Response:
        response = await send(self, request)
        if request.method == "POST" and "/chat/completions" in str(request.url):
            response.stream = Wire(request, response)
        return response

    httpx2.AsyncHTTPTransport.handle_async_request = recorded


async def ask(client: httpx.AsyncClient, tid: str, scope: dict[str, str], body: Json) -> Json:
    start, written, problem, visual = time.perf_counter(), "", "", None
    headers = scope | {"X-KS-Capture": "1"}
    async with client.stream("POST", "/api/chat", json=body, headers=headers) as reply:
        if reply.status_code != 200:
            return {"answer": "", "problem": (await reply.aread()).decode(), "seconds": 0}
        async for line in reply.aiter_lines():
            event: Json = json.loads(line[6:]) if line.startswith("data: ") else {}
            if event.get("type") == "TEXT_MESSAGE_CONTENT":
                visual = visual or round(time.perf_counter() - start, 1)
                written += event["delta"]
            if event.get("type") == "RUN_ERROR":
                problem = str(event.get("message"))
    seconds = round(time.perf_counter() - start, 1)
    return {"answer": written, "problem": problem, "seconds": seconds, "first_text": visual}


async def compare(client: httpx.AsyncClient, tid: str, wires: list[Wire]) -> Json:
    """The inspector's newest run of this chat, against the wire and the provider's own counts."""
    run: Json = (await client.get(f"/api/inspector/{tid}")).json()[-1]
    stored: Json = (await client.get("/api/meta")).json()["threads"][tid]["runs"][-1]
    same: list[bool] = []
    for wire, request in zip(wires, run["requests"], strict=False):
        url = f"/api/inspector/{tid}/{run['run_id']}/requests/{request['number']}"
        body: Json = (await client.get(url)).json()
        same.append(
            body["text"] == wire.sent.decode()
            and request["bytes"] == len(wire.sent)
            and not body["redacted"]
            and body["state"] == "complete"
        )
    events = [wire.events() for wire in wires]
    none: Json = {}
    usage = [next((e["usage"] for e in reversed(ev) if e.get("usage")), none) for ev in events]
    details: list[Json] = [u.get("prompt_tokens_details") or none for u in usage]
    totals: Json = run["totals"]
    chats = [s for s in run["spans"] if s["name"] == "chat"]
    return {
        "requests_on_the_wire": len(wires),
        "requests_shown": len(run["requests"]),
        "bodies_identical": sum(same),
        "outcomes": sorted({r["outcome"] for r in run["requests"]}),
        "incomplete": run["incomplete"],
        "spans_without_request": sum(
            "kubescryer.inference.attempts" not in s["attributes"] for s in chats
        ),
        "provider_says": {
            "input": sum(u.get("prompt_tokens", 0) for u in usage),
            "cached": sum(d.get("cached_tokens") or 0 for d in details),
            "output": sum(u.get("completion_tokens", 0) for u in usage),
            "cost_usd": round(sum(u.get("cost") or 0 for u in usage), 6),
        },
        "panel_says": totals,
        "stored_usage": stored.get("usage"),
        "served_by": sorted({str(e["provider"]) for ev in events for e in ev if e.get("provider")}),
        "destinations": sorted({r["destination"] for r in run["requests"]}),
        "header_names": sorted({h for w in wires for h in w.header_names}),
        "lookups": [
            {"tool": s["attributes"].get("gen_ai.tool.name")}
            | {
                k.removeprefix("kubescryer."): v
                for k, v in s["attributes"].items()
                if k.startswith("kubescryer.")
            }
            for s in run["spans"]
            if s["name"] == "execute_tool"
        ],
    }


async def main() -> None:
    model, kubeconfig, local = Inference.parse(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    (local / "clusters").mkdir(parents=True, exist_ok=True)
    shutil.copy(kubeconfig, local / "clusters")
    context = kubeconfig.stem
    settings = Settings(home=local, port=PORT)
    store = Store(settings.database)
    store.set_inference(model)
    store.acknowledge(context, model.label)
    store.set_preference("inspector", True)
    record_the_wire()
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), host="127.0.0.1", port=PORT, log_level="warning")
    )
    serving = asyncio.create_task(server.serve())
    rows: list[Json] = []
    answers: list[Json] = []
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORT}", timeout=300) as client:
        while not server.started:  # noqa: ASYNC110 (uvicorn has no event for it)
            await asyncio.sleep(0.05)
        await client.get("/")
        for namespace, fields, questions in CHATS:
            await client.put("/api/settings/field_selection", json={"on": fields})
            scope = {"X-KS-Context": context, "X-KS-Namespace": namespace}
            first = {"id": "u1", "role": "user", "content": questions[0]}
            made = await client.post(
                "/api/threads/create", json={"messages": [first]}, headers=scope
            )
            tid: str = made.json()["id"]
            for number, question in enumerate(questions, 1):
                before = len(Wire.seen)
                body = ask_body(tid, (f"u{number}", "user", question))
                said = await ask(client, tid, scope, body)
                row = {"question": question, "namespace": namespace, "field_selection": fields}
                row |= {k: v for k, v in said.items() if k != "answer"}
                if Wire.seen[before:]:
                    row |= await compare(client, tid, Wire.seen[before:])
                rows.append(row)
                answers.append({"question": question, "answer": said["answer"]})
                print(json.dumps(row), flush=True)
                (local / "answers.json").write_text(json.dumps(answers, indent=1), encoding="utf-8")
    path = OUT.with_name("real.json")
    path.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("done", flush=True)
    await serving


if __name__ == "__main__":
    asyncio.run(main())

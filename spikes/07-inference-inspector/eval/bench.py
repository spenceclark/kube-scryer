"""What the inspector costs: the same question with it off, on, and on with captured content.

    uv run --project server python spikes/07-inference-inspector/eval/bench.py [REPEATS]

Everything runs in this process, so the CPU time includes the fakes and this client. They do the
same work in every mode, so the differences are the inspector's.
"""

import asyncio
import gc
import hashlib
import json
import random
import statistics
import sys
import threading
import time
import tracemalloc
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fakes import FakeProvider, cluster
from kubescryer.api import Backend, create_app
from serve import LOCAL, prepare
from tests.test_api import SCOPE, ask_body

PORT = 8899
MODES = ("off", "numbers", "content")
OUT = Path(__file__).resolve().parents[1] / "evidence" / "bench.json"
# With delays like a fast hosted model, and without any, where only our own work is left.
SETUPS = {"delays": (0.3, 0.01), "no delays": (0.0, 0.0)}


async def ask(client: httpx.AsyncClient, mode: str, toggle: bool = True) -> dict[str, Any]:
    if toggle:
        await client.put("/api/settings/inspector", json={"on": mode != "off"})
    message = {"id": "u1", "role": "user", "content": "How are the pods?"}
    created = await client.post("/api/threads/create", json={"messages": [message]}, headers=SCOPE)
    tid = created.json()["id"]
    headers = SCOPE | ({"X-KS-Capture": "1"} if mode == "content" else {})
    body = ask_body(tid, ("u1", "user", "How are the pods?"))
    written = ""
    visual = 0.0
    cpu, start = time.process_time(), time.perf_counter()
    async with client.stream("POST", "/api/chat", json=body, headers=headers) as reply:
        async for line in reply.aiter_lines():
            if not line.startswith("data: "):
                continue
            event: dict[str, Any] = json.loads(line[6:])
            if event["type"] == "TEXT_MESSAGE_CONTENT":
                written += event["delta"]
                # The line that holds the first data is complete, so it can be drawn.
                if (
                    not visual
                    and "PodGrid(" in written
                    and written.rpartition("PodGrid(")[2].count("\n")
                ):
                    visual = time.perf_counter() - start
    total = time.perf_counter() - start
    cpu = time.process_time() - cpu
    assert visual, "no visual"
    result: dict[str, Any] = {
        "visual_ms": round(visual * 1000, 2),
        "total_ms": round(total * 1000, 2),
        "cpu_ms": round(cpu * 1000, 2),
        "answer": hashlib.sha256(written.encode()).hexdigest()[:12],
    }
    if mode != "off":
        [run] = (await client.get(f"/api/inspector/{tid}")).json()
        assert run["totals"]["model_requests"] == len(run["requests"]) == 3
        assert all((r["body"] == "complete") == (mode == "content") for r in run["requests"])
        result["totals"] = run["totals"]
    return result


@asynccontextmanager
async def running(
    provider: FakeProvider, fields: bool = True
) -> AsyncGenerator[tuple[httpx.AsyncClient, Backend]]:
    settings = prepare(LOCAL / "bench", provider, PORT, fields)
    app = create_app(settings, connect=cluster().session)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:  # noqa: ASYNC110 (uvicorn has no event for it)
        await asyncio.sleep(0.05)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORT}", timeout=60) as client:
        await client.get("/")
        yield client, app.state.backend
    server.should_exit = True
    await asyncio.to_thread(thread.join, 15)


async def latency(name: str, repeats: int) -> dict[str, Any]:
    rows: dict[str, list[dict[str, Any]]] = {mode: [] for mode in MODES}
    async with running(FakeProvider(*SETUPS[name])) as (client, _):
        for mode in MODES:  # warm up
            await ask(client, mode)
        for _ in range(repeats):
            for mode in random.sample(MODES, len(MODES)):
                rows[mode].append(await ask(client, mode))
    assert len({row["answer"] for mode in MODES for row in rows[mode]}) == 1
    summary: dict[str, Any] = {}
    for mode in MODES:
        about: dict[str, float] = {}
        for key in ("visual_ms", "total_ms"):
            off = statistics.median(row[key] for row in rows["off"])
            here = statistics.median(row[key] for row in rows[mode])
            extra = [a[key] - b[key] for a, b in zip(rows[mode], rows["off"], strict=True)]
            about[key] = round(here, 1)
            about[f"{key}_extra"] = round(statistics.median(extra), 1)  # median of the pairs
            about[f"{key}_percent"] = round(100 * (here / off - 1), 1)
        # Windows counts CPU time in steps of 15.6 ms, so only the mean says something.
        about["cpu_ms_mean"] = round(statistics.mean(row["cpu_ms"] for row in rows[mode]), 1)
        summary[mode] = about
    return {"repeats": repeats, "summary": summary, "runs": rows}


async def memory(questions: int) -> dict[str, Any]:
    """Python memory that stays after many questions, which includes their conversations."""
    held: dict[str, Any] = {"questions": questions}
    for mode in MODES:
        async with running(FakeProvider(0, 0)) as (client, backend):
            await client.put("/api/settings/inspector", json={"on": mode != "off"})
            await ask(client, mode, toggle=False)
            gc.collect()
            tracemalloc.start()
            for _ in range(questions):
                await ask(client, mode, toggle=False)
            gc.collect()
            current, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            runs = backend.inspector._runs.values()  # pyright: ignore[reportPrivateUsage]
            bodies = [len(b) for r in runs for b in r.bodies.values()]
            held[mode] = {"kept": current, "peak": peak, "runs": len(runs), "bodies": sum(bodies)}
    return held


async def fields() -> dict[str, Any]:
    """The same question with Spike 6's field selection off and on."""
    found: dict[str, Any] = {}
    for on in (False, True):
        async with running(FakeProvider(0, 0), on) as (client, _):
            found["on" if on else "off"] = (await ask(client, "numbers"))["totals"]
    return found


async def main() -> None:
    repeats = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    results: dict[str, Any] = {name: await latency(name, repeats) for name in SETUPS}
    results["memory"] = await memory(50)
    results["field selection"] = await fields()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8", newline="\n")
    for name in SETUPS:
        print(name, json.dumps(results[name]["summary"], indent=1))
    print(json.dumps([results["memory"], results["field selection"]], indent=1))


if __name__ == "__main__":
    asyncio.run(main())

"""Ask every question in every arm, and compare answers, tokens, bytes and times.

    uv run --project server python spikes/06-field-selection/eval/run.py [--reps 3]
        [--arms off on generic-off generic-on] [--only QUESTION ...] [--out FILE]

Needs the spike's cluster and an ANTHROPIC_API_KEY. About $0.06 a question.
Each repetition starts fresh servers, so its first questions meet an empty schema cache.
"""

import argparse
import json
import platform
import re
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx
from kubescryer.cluster.registry import ClusterRegistry, read_context
from oracle import LOCAL, QUESTIONS, Question
from serve import ARMS, MODEL

type Json = dict[str, Any]

HERE = Path(__file__).parent
CLUSTER = "spike6"
PORTS = dict(zip(ARMS, range(8931, 8935), strict=True))
CANARY = re.compile(r"CANARY-[\w-]+")


@dataclass
class Server:
    arm: str
    process: subprocess.Popen[bytes]
    http: httpx.Client

    @property
    def home(self) -> Path:
        return LOCAL / self.arm

    def lines(self, name: str) -> list[Json]:
        path = self.home / name
        if not path.exists():
            return []
        rows = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return [json.loads(row) for row in rows if row.startswith("{")]


def start(arm: str) -> Server:
    home = LOCAL / arm
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    identity = read_context(LOCAL / "kind-kubescryer-spike6-kubescryer.kubeconfig")
    ClusterRegistry(home / "clusters").add(identity, CLUSTER)
    command = [sys.executable, str(HERE / "serve.py"), arm, str(PORTS[arm])]
    with (home / "events.log").open("wb") as errors:
        process = subprocess.Popen(command, stderr=errors)
    http = httpx.Client(base_url=f"http://127.0.0.1:{PORTS[arm]}", timeout=320)
    for _ in range(120):
        try:
            http.get("/")
            break
        except httpx.TransportError:
            time.sleep(0.5)
    http.post(f"/api/clusters/{CLUSTER}/acknowledge").raise_for_status()
    return Server(arm, process, http)


def ask(server: Server, question: Question, thread: str | None) -> Json:
    """One question, with everything that can be observed about its run."""
    scope = {"X-KS-Context": CLUSTER, "X-KS-Namespace": "All"}
    message = {"id": str(uuid.uuid4()), "role": "user", "content": question.text}
    if thread is None:
        made = server.http.post("/api/threads/create", json={"messages": [message]}, headers=scope)
        thread = str(made.raise_for_status().json()["id"])
    seen = len(server.lines("requests.jsonl")), len(server.lines("events.log"))
    body: Json = {"threadId": thread, "runId": "r", "tools": [], "context": []}
    segments: dict[str, list[tuple[float, str]]] = {}
    calls: dict[str, Json] = {}
    began = time.monotonic()
    chat = {"json": body | {"messages": [message]}, "headers": scope}
    with server.http.stream("POST", "/api/chat", **chat) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            event = json.loads(line[6:])
            at = round(time.monotonic() - began, 2)
            match event["type"]:
                case "TEXT_MESSAGE_CONTENT":
                    segments.setdefault(event["messageId"], []).append((at, event["delta"]))
                case "TOOL_CALL_START":
                    calls[event["toolCallId"]] = {"tool": event["toolCallName"], "arguments": ""}
                case "TOOL_CALL_ARGS":
                    calls[event["toolCallId"]]["arguments"] += event["delta"]
                case "TOOL_CALL_RESULT":
                    content = str(event["content"])
                    calls[event["toolCallId"]] |= {
                        "bytes": len(content.encode()),
                        "failed": content.startswith('{"error"'),
                    }
                case _:
                    pass
    seconds = round(time.monotonic() - began, 2)
    run = server.http.get("/api/meta").json()["threads"][thread]["runs"][-1]
    requests = server.lines("requests.jsonl")[seen[0] :]
    events = server.lines("events.log")[seen[1] :]
    sent = [json.dumps(r["body"], ensure_ascii=False) for r in requests]
    return {
        "arm": server.arm,
        "question": question.id,
        "thread": thread,
        "status": run["status"],
        "seconds": seconds,
        "usage": run["usage"],
        "warnings": run["warnings"],
        "calls": list(calls.values()),
        "tool_result_bytes": sum(c.get("bytes", 0) for c in calls.values()),
        # Tool results and earlier turns are sent again with every request; this counts each time.
        "sent_bytes": sum(len(s.encode()) for s in sent),
        "sent_cluster_bytes": sum(cluster_bytes(r["body"]) for r in requests),
        "canaries_sent": sorted({c for s in sent for c in CANARY.findall(s)}),
        "projections": [e for e in events if e["event"] == "projection"],
        "schema_reads": [e for e in events if e["event"] == "schema"],
        "segments": list(segments.values()),
    }


def cluster_bytes(body: Json) -> int:
    """Tool results in one request: everything in it that came from the cluster."""
    return sum(
        len(json.dumps(block["content"], ensure_ascii=False).encode())
        for message in body["messages"]
        if isinstance(message["content"], list)
        for block in message["content"]
        if block["type"] == "tool_result"
    )


def ask_all(server: Server, questions: list[Question], rep: int) -> list[Json]:
    threads: dict[str, str] = {}
    results: list[Json] = []
    for question in questions:
        try:
            result = ask(server, question, threads.get(question.follows or ""))
            threads[question.id] = result["thread"]
        except (httpx.HTTPError, KeyError, IndexError) as e:  # a lost run counts as a failure
            result = {"arm": server.arm, "question": question.id, "status": "lost", "segments": []}
            result["error"] = f"{type(e).__name__}: {e}"
        results.append(result | {"rep": rep})
        usage = result.get("usage") or {}
        print(
            f"  {rep} {server.arm:12} {question.id:13} {result['status']:9}"
            f"{result.get('seconds', 0):6} s {usage.get('input_tokens', 0):8,} in "
            f"{len(result.get('calls', []))} calls",
            flush=True,
        )
    return results


def judge(results: list[Json]) -> None:
    """Add what each answer draws, and what is wrong with it."""
    drawn = subprocess.run(
        ["node", str(HERE / "render.mjs")],
        input=json.dumps(results),
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    checks = {q.id: q.check() for q in QUESTIONS}
    for result, answer in zip(results, json.loads(drawn.stdout), strict=True):
        result["answer"] = "\n---\n".join(
            "".join(text for _, text in segment) for segment in result.pop("segments")
        )
        result["components"] = answer["components"]
        result["first_visual"] = answer["firstVisual"]
        result["problems"] = checks[result["question"]](answer["records"])
        if result["status"] != "complete":
            result["problems"].append(f"run ended as {result['status']}")
        if answer["invalid"]:
            result["problems"].append(f"{answer['invalid']} invalid parts in the program")


def median(values: list[float]) -> float | None:
    return round(statistics.median(values), 2) if values else None


def summary(results: list[Json]) -> Json:
    table: Json = {}
    for arm in dict.fromkeys(r["arm"] for r in results):
        mine = [r for r in results if r["arm"] == arm]
        groups = {"all": mine} | {
            q: [r for r in mine if r["question"] == q]
            for q in dict.fromkeys(r["question"] for r in mine)
        }
        table[arm] = {name: figures(group) for name, group in groups.items()}
    return table


def figures(runs: list[Json]) -> Json:
    done = [r for r in runs if r.get("usage")]
    return {
        "runs": len(runs),
        "correct": sum(not r["problems"] for r in runs),
        "input_tokens": median([r["usage"]["input_tokens"] for r in done]),
        "output_tokens": median([r["usage"]["output_tokens"] for r in done]),
        "requests": median([r["usage"]["requests"] for r in done]),
        "tool_calls": median([len(r["calls"]) for r in done]),
        "failed_calls": sum(c.get("failed", False) for r in done for c in r["calls"]),
        "tool_result_bytes": median([r["tool_result_bytes"] for r in done]),
        "sent_cluster_bytes": median([r["sent_cluster_bytes"] for r in done]),
        "cost_usd": round(sum(r["usage"]["cost_usd"] or 0 for r in done), 4),
        "first_visual": median([r["first_visual"] for r in done if r["first_visual"]]),
        "seconds": median([r["seconds"] for r in done]),
        "canaries_sent": sorted({c for r in done for c in r["canaries_sent"]}),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--arms", nargs="+", choices=list(ARMS), default=list(ARMS))
    parser.add_argument("--only", nargs="+", choices=[q.id for q in QUESTIONS])
    parser.add_argument("--out", type=Path, default=LOCAL / "results.json")
    args = parser.parse_args()
    questions = [q for q in QUESTIONS if not args.only or q.id in args.only]
    results: list[Json] = []
    for rep in range(1, args.reps + 1):
        servers = [start(arm) for arm in args.arms]
        try:
            # The arms run side by side, so a slow spell at the provider hits all of them.
            with ThreadPoolExecutor(len(servers)) as pool:
                runs = pool.map(lambda s: ask_all(s, questions, rep), servers)  # noqa: B023
                results += [r for per_arm in runs for r in per_arm]
        finally:
            for server in servers:
                server.process.terminate()
                server.process.wait()
                server.http.close()
                kept = LOCAL / f"{server.arm}-rep{rep}"
                shutil.rmtree(kept, ignore_errors=True)
                shutil.copytree(server.home, kept)
    judge(results)
    about = {
        "date": time.strftime("%Y-%m-%d"),
        "model": MODEL,
        "python": platform.python_version(),
        "packages": {p: version(p) for p in ("pydantic-ai-slim", "anthropic", "ag-ui-protocol")},
        "questions": {q.id: q.text for q in questions},
        "summary": summary(results),
        "runs": results,
    }
    args.out.write_text(json.dumps(about, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({a: s["all"] for a, s in about["summary"].items()}, indent=1))
    for r in results:
        if r["problems"]:
            print(r["rep"], r["arm"], r["question"], r["problems"][:6])


if __name__ == "__main__":
    main()

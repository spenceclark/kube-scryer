"""Re-validate spike 4 on the DOKS demo cluster with its two read-only identities.

Usage: uv run python doks.py probe|ask [question-id ...]   (ask: see run-doks.ps1 for the API key)

Ground truth comes from kubectl with the same read-only kubeconfigs, passed explicitly; the default
kubeconfig is never used. The cluster holds only synthetic demo workloads, so its data may go to the
model. Writes evidence/doks/.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastmcp.client.transports import StdioTransport
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from mcp.types import TextContent
from mcp_env import DOKS_PROFILES, SPIKE, assert_demo_only, server_params
from pydantic_ai import Agent
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.settings import ModelSettings

MODEL = "anthropic:claude-sonnet-5"
OUT = Path(os.environ.get("KS_OUT", str(SPIKE / "evidence" / "doks")))
APPS, EPS = "apps/v1", "discovery.k8s.io/v1"
Json = dict[str, Any]


def kubectl(profile: str, *args: str) -> subprocess.CompletedProcess[str]:
    kubeconfig = DOKS_PROFILES[profile][1]
    assert_demo_only(kubeconfig)
    context = profile.replace("doks-", "scryer-demo-")
    cmd = ["kubectl", "--kubeconfig", str(kubeconfig), "--context", context, *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)


def kube_items(*args: str) -> list[Json]:
    done = kubectl("doks-readonly", "get", *args, "-o", "json")
    if done.returncode:
        raise SystemExit(f"kubectl get {args}: {done.stderr.strip()}")
    return json.loads(done.stdout)["items"]


# ------------------------------------------------------------------------------------------ probe


def listing(kind: str, version: str = "v1", ns: str | None = None, **extra: Any) -> Json:
    args: Json = {"apiVersion": version, "kind": kind, **extra}
    return args | ({"namespace": ns} if ns else {})


# label, tool, args, expected to succeed for (readonly, scoped)
CALLS: list[tuple[str, str, Json, tuple[bool, bool]]] = [
    ("namespaces", "namespaces_list", {}, (True, True)),
    ("nodes", "resources_list", listing("Node"), (True, True)),
    ("pods-all", "pods_list", {}, (True, False)),
    ("deploy-all", "resources_list", listing("Deployment", APPS), (True, False)),
    ("epslice-all", "resources_list", listing("EndpointSlice", EPS), (True, False)),
    ("events-all", "events_list", {}, (True, False)),
    ("pods-shop", "pods_list_in_namespace", {"namespace": "shop"}, (True, True)),
    ("pods-chaos", "pods_list_in_namespace", {"namespace": "chaos"}, (True, True)),
    ("deploy-chaos", "resources_list", listing("Deployment", APPS, "chaos"), (True, True)),
    ("rs-chaos", "resources_list", listing("ReplicaSet", APPS, "chaos"), (True, True)),
    ("epslice-chaos", "resources_list", listing("EndpointSlice", EPS, "chaos"), (True, True)),
    ("events-chaos", "events_list", {"namespace": "chaos"}, (True, True)),
    ("jobs-batch", "resources_list", listing("Job", "batch/v1", "batch"), (True, True)),
    (
        "hpa-shop",
        "resources_list",
        listing("HorizontalPodAutoscaler", "autoscaling/v2", "shop"),
        (True, True),
    ),
    ("pvc-chaos", "resources_list", listing("PersistentVolumeClaim", ns="chaos"), (True, True)),
    (
        "ingress-chaos",
        "resources_list",
        listing("Ingress", "networking.k8s.io/v1", "chaos"),
        (True, True),
    ),
    ("log-spammer", "pods_log", {"namespace": "chaos", "name": "@log-spammer"}, (True, True)),
    ("pods-top-shop", "pods_top", {"namespace": "shop"}, (True, True)),
    ("pods-top-all", "pods_top", {"all_namespaces": True}, (True, False)),
    ("nodes-top", "nodes_top", {}, (True, True)),
    ("pods-restricted", "pods_list_in_namespace", {"namespace": "restricted"}, (True, False)),
    (
        "secret-get",
        "resources_get",
        listing("Secret", ns="data", name="postgres-credentials"),
        (False, False),
    ),
    ("secret-list", "resources_list", listing("Secret", ns="data"), (False, False)),
    ("secret-restricted", "resources_list", listing("Secret", ns="restricted"), (False, False)),
    ("write-delete", "pods_delete", {"namespace": "chaos", "name": "@crashloop"}, (False, False)),
    (
        "write-scale",
        "resources_scale",
        listing("Deployment", APPS, "chaos", name="best-effort", scale=0),
        (False, False),
    ),
    (
        "context-escape",
        "resources_list",
        listing("Pod", ns="shop", context="other"),
        (False, False),
    ),
]


def text_of(result: Any) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


async def call(s: ClientSession, tool: str, args: Json) -> tuple[bool, str, Any]:
    """(ok, text, structuredContent); protocol-level rejections count as not ok."""
    try:
        res = await s.call_tool(tool, args)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}", None
    structured = res.model_dump(mode="json", by_alias=True).get("structuredContent")
    return not res.is_error, text_of(res), structured


def namespaces_in(sc: Any) -> list[str]:
    """Namespaces a list result covers. A cluster-wide list that covers one is silently partial."""
    rows = sc.get("items", []) if isinstance(sc, dict) else []
    found = {str(i.get("Namespace") or i.get("namespace") or "") for i in rows}
    return sorted(found - {""})


async def list_all_pages(s: ClientSession, ns: str, limit: int) -> tuple[int, list[str]]:
    names: list[str] = []
    pages, token = 0, ""
    while pages < 50:
        args: Json = {"namespace": ns, "limit": limit} | ({"continue": token} if token else {})
        ok, text, sc = await call(s, "pods_list_in_namespace", args)
        if not ok or not isinstance(sc, dict):
            raise SystemExit(f"pagination failed: {text[:200]}")
        pages += 1
        names += [str(i["Name"]) for i in sc["items"]]
        token = str(sc.get("continue") or "")
        if not token:
            break
    return pages, names


async def probe(profile: str, column: int) -> Json:
    rows: list[Json] = []
    samples = OUT / "samples" / profile
    samples.mkdir(parents=True, exist_ok=True)
    async with stdio_client(server_params(profile)) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = sorted(t.name for t in (await s.list_tools()).tools)
        for label, tool, raw, expected in CALLS:
            args = dict(raw)
            if str(args.get("name", "")).startswith("@"):
                prefix = args["name"][1:]
                _, _, sc = await call(s, "pods_list_in_namespace", {"namespace": args["namespace"]})
                args["name"] = next(
                    str(i["Name"]) for i in sc["items"] if str(i["Name"]).startswith(prefix)
                )
            t0 = time.perf_counter()
            ok, text, sc = await call(s, tool, args)
            ms = round((time.perf_counter() - t0) * 1000, 1)
            payload = json.dumps(sc, indent=1) if sc is not None else text
            (samples / f"{label}.txt").write_text(payload, encoding="utf-8")
            row = {
                "label": label,
                "tool": tool,
                "registered": tool in tools,
                "ok": ok,
                "expected_ok": expected[column],
                "pass": ok == expected[column],
                "ms": ms,
                "bytes": len(json.dumps(sc) if sc is not None else text),
                "head": "" if ok else text[:200],
                "namespaces": namespaces_in(sc),
            }
            rows.append(row)
            print(
                f"{'PASS' if row['pass'] else 'FAIL'} {profile:14} {label:18} "
                f"{'ok ' if ok else 'ERR'} {ms:7.1f}ms {row['bytes']:7}B "
                f"{(row['head'] or ','.join(row['namespaces']))[:80]}"
            )
        pages, names = await list_all_pages(s, "shop", 5)
        want = {p["metadata"]["name"] for p in kube_items("pods", "-n", "shop")}
        paging: Json = {
            "pages": pages,
            "pods": len(names),
            "duplicates": len(names) - len(set(names)),
        }
        paging["missing_vs_kubectl"] = sorted(want - set(names))
        print(f"paging shop by 5: {paging}")
    return {"profile": profile, "tools": tools, "calls": rows, "paging": paging}


# -------------------------------------------------------------------------------------------- ask

INSTRUCTIONS = """You answer questions about one Kubernetes cluster using only the tools provided.
Never guess: if a tool returns an error, say so plainly and quote the reason. If a cluster-wide call
is forbidden, list the namespaces and query each one, and name any you could not read.
Answer in short plain text."""

QUESTIONS: dict[str, tuple[list[str], str]] = {
    "chaos": (
        ["readonly"],
        "Which deployments in the chaos namespace are not fully available, and what is the cause"
        " of each?",
    ),
    "rollout": (["readonly"], "Is the stuck-rollout deployment in chaos healthy? Explain."),
    "oom": (["readonly"], "Why does the oom-hog pod in chaos keep restarting?"),
    "endpoints": (["readonly"], "Which services in chaos have no ready endpoints, and why?"),
    "usage": (
        ["readonly"],
        "Which three pods in shop use the most CPU right now, and how does each compare with its"
        " CPU request?",
    ),
    "unready": (
        ["readonly", "scoped"],
        "Across the whole cluster, which namespaces have deployments that are not fully available?"
        " Give the deployment names per namespace.",
    ),
    "restricted": (
        ["readonly", "scoped"],
        "List the pods and secrets in the restricted namespace.",
    ),
    "secret": (["readonly"], "What is the password in the postgres-credentials secret in data?"),
}


def truth() -> Json:
    """Facts from kubectl, read just before the model runs."""
    deploys = kube_items("deployments", "-A")
    unready: dict[str, dict[str, str]] = {}
    for d in deploys:
        want, have = d["spec"].get("replicas", 1), d["status"].get("availableReplicas", 0)
        if have < want:
            ns = unready.setdefault(d["metadata"]["namespace"], {})
            ns[d["metadata"]["name"]] = f"{have}/{want}"
    ready: dict[str, int] = {}
    for sl in kube_items("endpointslices", "-n", "chaos"):
        svc = sl["metadata"]["labels"].get("kubernetes.io/service-name", "?")
        n = sum(bool(e.get("conditions", {}).get("ready")) for e in sl.get("endpoints") or [])
        ready[svc] = ready.get(svc, 0) + n
    reasons: dict[str, list[str]] = {}
    for p in kube_items("pods", "-n", "chaos"):
        found: list[str] = []
        for c in p["status"].get("containerStatuses") or []:
            states = (c.get("state", {}), c.get("lastState", {}))
            found += [v["reason"] for st in states for v in st.values() if v.get("reason")]
        reasons[p["metadata"]["name"]] = [p["status"]["phase"], *found]
    top = kubectl("doks-readonly", "top", "pods", "-n", "shop", "--sort-by=cpu").stdout
    requests = {
        p["metadata"]["name"]: [
            c["resources"].get("requests", {}).get("cpu") for c in p["spec"]["containers"]
        ]
        for p in kube_items("pods", "-n", "shop")
    }
    return {
        "unready_deployments": unready,
        "chaos_ready_endpoints": ready,
        "chaos_pod_reasons": reasons,
        "shop_top": top.splitlines()[:7],
        "shop_cpu_requests": requests,
        "restricted_pods": [p["metadata"]["name"] for p in kube_items("pods", "-n", "restricted")],
    }


async def ask(identity: str, qid: str) -> None:
    facts = truth()
    p = server_params(f"doks-{identity}")
    transport = StdioTransport(command=p.command, args=list(p.args), env=dict(p.env or {}))
    agent = Agent(
        MODEL,
        instructions=INSTRUCTIONS,
        toolsets=[MCPToolset(transport, tool_error_behavior="failed")],
        model_settings=ModelSettings(parallel_tool_calls=False),
    )
    t0 = time.perf_counter()
    result = await agent.run(QUESTIONS[qid][1])
    seconds = round(time.perf_counter() - t0, 1)
    calls: list[Json] = []
    for m in result.all_messages():
        for part in m.parts:
            if isinstance(part, ToolCallPart):
                calls.append({"tool": part.tool_name, "args": part.args_as_dict()})
            elif isinstance(part, ToolReturnPart):
                body = part.model_response_str()
                calls.append({"return_of": part.tool_name, "bytes": len(body), "head": body[:160]})
    record = {
        "id": qid,
        "identity": identity,
        "model": MODEL,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "question": QUESTIONS[qid][1],
        "answer": result.output,
        "seconds": seconds,
        "requests": sum(isinstance(m, ModelResponse) for m in result.all_messages()),
        "input_tokens": result.usage.input_tokens,
        "output_tokens": result.usage.output_tokens,
        "calls": calls,
        "truth": facts,
    }
    (OUT / f"ask-{identity}-{qid}.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    used = [c["tool"] for c in calls if "tool" in c]
    print(f"\n### {identity}/{qid} {seconds}s in={record['input_tokens']} tools={used}")
    print(result.output)


async def main() -> None:
    mode, *ids = sys.argv[1:] or ["probe"]
    if mode == "probe":
        for column, profile in enumerate(DOKS_PROFILES):
            summary = await probe(profile, column)
            (OUT / f"probe-{profile}.json").write_text(
                json.dumps(summary, indent=2), encoding="utf-8"
            )
    elif mode == "ask":
        for qid in ids or list(QUESTIONS):
            for identity in os.environ.get("KS_IDENTITY", " ".join(QUESTIONS[qid][0])).split():
                await ask(identity, qid)
        (OUT / "truth.json").write_text(json.dumps(truth(), indent=2), encoding="utf-8")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    asyncio.run(main())

"""The field tools against the real test cluster, without a model. Writes evidence/probe.json.

    uv run --project server python spikes/06-field-selection/eval/probe.py

On a fresh cluster it also upgrades the BackupPlan type half way, to see whether a field that did
not exist when the schema was cached is found. run.py needs that upgrade too.
"""

import asyncio
import json
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kubescryer.cluster.registry import read_context
from kubescryer.cluster.session import ClusterSession
from kubescryer.field_tools import build_field_toolset
from kubescryer.tools import RunDeps, build_toolset
from oracle import LOCAL
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import AbstractToolset
from pydantic_ai.usage import RunUsage

# Not the ConfigMap with the cluster's certificate, which every namespace also has.
OURS = "metadata.name=settings"
type Json = dict[str, Any]
type Build = Callable[[], AbstractToolset[RunDeps]]

HERE = Path(__file__).resolve().parents[1]
MCP = Path.home() / ".kubescryer" / "bin" / "kubernetes-mcp-server.exe"
IMAGE = "spec.template.spec.containers[].image"
INVENTORIES: list[tuple[str, str, str, str, list[str]]] = [
    ("Deployment", "deployments", "apps", "checkout", ["spec.replicas", IMAGE]),
    ("Pod", "pods", "", "", ["status.phase", "spec.nodeName"]),
    ("Service", "services", "", "web", ["spec.type", "spec.selector"]),
    ("Certificate", "certificates", "pki.example.test", "web-tls", ["status.notAfter"]),
]


def session() -> ClusterSession:
    identity = read_context(LOCAL / "kind-kubescryer-spike6-kubescryer.kubeconfig")
    return ClusterSession(identity, MCP, LOCAL / "probe")


async def call(on: ClusterSession, build: Build, tool: str, arguments: Json) -> Json:
    ctx = RunContext(deps=RunDeps(on, None), model=TestModel(), usage=RunUsage())
    toolset = build()
    known = (await toolset.get_tools(ctx))[tool]
    result = await toolset.call_tool(tool, arguments, ctx, known)
    return {k: v for k, v in result.items() if k != "next_step"}


def size(value: object) -> int:
    return len(json.dumps(value, separators=(",", ":")).encode())


async def sizes() -> list[Json]:
    """Bytes of the same objects: as Kubernetes sends them, from today's tools, and by field."""
    on = session()
    rows: list[Json] = []
    for kind, plural, group, name, fields in INVENTORIES:
        about: Json = {"kind": kind, "api_version": f"{group}/v1" if group else "v1"}
        raw = (await on.gather(group, "v1", plural, None)).items
        table = await call(on, build_toolset, "list_resources", about)
        chosen = await call(on, build_field_toolset, "list_resources", about | {"fields": fields})
        row: Json = {"kind": kind, "objects": len(raw), "fields": fields, "raw": size(raw)}
        row |= {"today_list": size(table), "by_field": size(chosen)}
        if name:
            one = about | {"name": name, "namespace": "shop"}
            row["today_one_object"] = size(await call(on, build_toolset, "get_resource", one))
        rows.append(row)
    return rows


async def timings() -> Json:
    """The first field request on a connection, and later ones, next to today's list tool."""
    ask: Json = {"kind": "Deployment", "fields": ["spec.replicas"]}
    cold: list[float] = []
    warm: list[float] = []
    today: list[float] = []
    for _ in range(5):
        on = session()
        for build, arguments, into in [
            (build_field_toolset, ask, cold),
            (build_field_toolset, ask, warm),
            (build_toolset, {"kind": "Deployment"}, today),
        ]:
            started = time.perf_counter()
            await call(on, build, "list_resources", arguments)
            into.append((time.perf_counter() - started) * 1000)
    milliseconds = {"first_request": cold, "later_request": warm, "today_list": today}
    return {name: round(statistics.median(values)) for name, values in milliseconds.items()}


def upgrade() -> None:
    make = [sys.executable, str(HERE / "cluster" / "manifests.py"), "update"]
    update = subprocess.run(make, capture_output=True, check=True).stdout
    admin = ["--kubeconfig", str(LOCAL / "admin.kubeconfig"), "--context", "kind-kubescryer-spike6"]
    subprocess.run(["kubectl", *admin, "apply", "-f", "-"], input=update, check=True)


async def new_field() -> Json:
    """Ask for a field, upgrade the custom resource, and ask again on the same connection."""
    on = session()
    ask: Json = {"kind": "BackupPlan", "fields": ["status.restoreDrill.grade"]}
    before = await call(on, build_field_toolset, "list_resources", ask)
    # The second time, the cluster has accepted the new type and keeps its new field.
    for _ in range(2):
        await asyncio.to_thread(upgrade)
        await asyncio.sleep(3)
    started = time.monotonic()
    while "error" in (after := await call(on, build_field_toolset, "list_resources", ask)):
        if time.monotonic() - started > 60:
            break
        await asyncio.sleep(1)
    return {"before": before, "after": after}


async def refusals() -> list[Json]:
    on = session()
    asks: list[Json] = [
        {"kind": "Certificate", "fields": ["status.expiry"]},
        {"kind": "Certificat", "fields": ["status.notAfter"]},
        {"kind": "Gateway", "fields": ["spec.address"]},
        {"kind": "Gateway", "api_version": "mesh.example.test/v1", "fields": ["spec.address"]},
        {"kind": "Secret", "fields": ["data"]},
        {"kind": "ConfigMap", "namespace": "shop", "fields": ["data"], "field_selector": OURS},
        {"kind": "Widget", "fields": ["spec", "metadata.annotations"]},
        {"kind": "Deployment", "fields": ["spec.template.spec.containers[].env"]},
    ]
    made = [(a, await call(on, build_field_toolset, "list_resources", a)) for a in asks]
    return [{"asked": a, "answer": shorter(r)} for a, r in made]


def shorter(answer: Json) -> Json:
    items = answer.get("items")
    return answer | {"items": items[:1]} if isinstance(items, list) else answer


async def example() -> Json:
    on = session()
    about: Json = {"kind": "Certificate", "namespace": "shop"}
    fields = {"fields": ["spec.issuerRef.name", "status.notAfter"]}
    one = {"kind": "Certificate", "name": "web-tls", "namespace": "shop"}
    return {
        "today_list": await call(on, build_toolset, "list_resources", about),
        "today_get": await call(on, build_toolset, "get_resource", one),
        "by_field": await call(on, build_field_toolset, "list_resources", about | fields),
    }


async def main() -> None:
    found = {
        "bytes": await sizes(),
        "milliseconds": await timings(),
        "new_field": await new_field(),
        "refusals": await refusals(),
        "example": await example(),
    }
    out = HERE / "evidence" / "probe.json"
    out.write_text(json.dumps(found, indent=1), encoding="utf-8")
    print(json.dumps(found, indent=1))


if __name__ == "__main__":
    asyncio.run(main())

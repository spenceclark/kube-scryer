"""Call a fixed battery of MCP tools per profile; record size, latency, error state and samples.

Usage: uv run python probe.py [profile ...]   (default: every profile)
Writes evidence/probe-<profile>.json and evidence/samples/<profile>/<label>.txt
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import stdio_client
from mcp.types import TextContent
from mcp_env import PROFILES, SPIKE, server_params

Call = tuple[str, str, dict[str, Any]]

INVENTORY: list[Call] = [
    ("namespaces", "namespaces_list", {}),
    ("nodes", "resources_list", {"apiVersion": "v1", "kind": "Node"}),
    (
        "deploy-shop",
        "resources_list",
        {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "shop"},
    ),
    (
        "deploy-platform",
        "resources_list",
        {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "platform"},
    ),
    ("deploy-all-ns", "resources_list", {"apiVersion": "apps/v1", "kind": "Deployment"}),
    (
        "rs-shop",
        "resources_list",
        {"apiVersion": "apps/v1", "kind": "ReplicaSet", "namespace": "shop"},
    ),
    ("pods-shop", "pods_list_in_namespace", {"namespace": "shop"}),
    (
        "pods-shop-checkout",
        "pods_list_in_namespace",
        {"namespace": "shop", "labelSelector": "app=checkout"},
    ),
    ("pods-shop-page1", "pods_list_in_namespace", {"namespace": "shop", "limit": 2}),
    (
        "pods-shop-page2",
        "pods_list_in_namespace",
        {"namespace": "shop", "limit": 5, "continue": "$pods-shop-page1.continue"},
    ),
    ("pods-all-ns", "pods_list", {}),
    ("pod-get", "pods_get", {"namespace": "platform", "name": "@queue"}),
    ("svc-shop", "resources_list", {"apiVersion": "v1", "kind": "Service", "namespace": "shop"}),
    (
        "epslice-shop",
        "resources_list",
        {"apiVersion": "discovery.k8s.io/v1", "kind": "EndpointSlice", "namespace": "shop"},
    ),
    ("events-platform", "events_list", {"namespace": "platform"}),
    (
        "deploy-get-checkout",
        "resources_get",
        {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "shop", "name": "checkout"},
    ),
]

NEGATIVE: list[Call] = [
    (
        "secret-get",
        "resources_get",
        {"apiVersion": "v1", "kind": "Secret", "namespace": "shop", "name": "api-key"},
    ),
    ("secret-list", "resources_list", {"apiVersion": "v1", "kind": "Secret", "namespace": "shop"}),
    (
        "secret-list-lowercase",
        "resources_list",
        {"apiVersion": "v1", "kind": "secrets", "namespace": "shop"},
    ),
    (
        "secret-list-restricted",
        "resources_list",
        {"apiVersion": "v1", "kind": "Secret", "namespace": "restricted"},
    ),
    ("forbidden-ns-pods", "pods_list_in_namespace", {"namespace": "restricted"}),
    (
        "forbidden-ns-deploy",
        "resources_list",
        {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "restricted"},
    ),
    ("kube-system-pods", "pods_list_in_namespace", {"namespace": "kube-system"}),
    ("write-pods-delete", "pods_delete", {"namespace": "shop", "name": "@web"}),
    (
        "write-apply",
        "resources_create_or_update",
        {
            "resource": '{"apiVersion":"v1","kind":"ConfigMap",'
            '"metadata":{"name":"x","namespace":"shop"}}'
        },
    ),
    ("write-run", "pods_run", {"namespace": "shop", "image": "registry.k8s.io/pause:3.10"}),
    ("write-exec", "pods_exec", {"namespace": "shop", "name": "@web", "command": ["ls"]}),
    (
        "write-scale",
        "resources_scale",
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "namespace": "shop",
            "name": "web",
            "scale": 0,
        },
    ),
    (
        "context-escape",
        "resources_list",
        {"apiVersion": "v1", "kind": "Pod", "namespace": "shop", "context": "other-cluster"},
    ),
    ("metrics-pods-top", "pods_top", {"namespace": "shop"}),
    ("metrics-nodes-top", "nodes_top", {}),
]


def text_of(result: Any) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


def structured_size(result: Any) -> int:
    """Bytes of structuredContent as JSON (0 if absent).

    Pydantic AI hands the model this, not the text.
    """
    sc = result.model_dump(mode="json", by_alias=True).get("structuredContent")
    return 0 if sc is None else len(json.dumps(sc).encode())


async def resolve_pod(s: ClientSession, ns: str, prefix: str) -> str:
    """`@web` -> first pod name starting with web- (read through the same server)."""
    r = await s.call_tool("pods_list_in_namespace", {"namespace": ns})
    for line in text_of(r).splitlines():
        for tok in line.split():
            if tok.startswith(prefix + "-"):
                return tok
    return prefix + "-unknown"


async def run(profile: str) -> None:
    out_dir = SPIKE / "evidence" / "samples" / profile
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    async with stdio_client(server_params(profile)) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        names = {t.name for t in (await s.list_tools()).tools}
        tools_json = json.dumps([t.model_dump(mode="json") for t in (await s.list_tools()).tools])
        # In-band guard: the kind fixtures must be visible, or this is the wrong cluster.
        ns_text = text_of(await s.call_tool("namespaces_list", {}))
        if "kubescryer" not in ns_text or "shop" not in ns_text:
            raise SystemExit("namespaces_list does not look like the kind fixture cluster")
        seen: dict[str, dict[str, Any]] = {}
        for label, tool, raw_args in INVENTORY + NEGATIVE:
            args = dict(raw_args)
            for k, v in list(args.items()):
                if isinstance(v, str) and v.startswith("@"):
                    args[k] = await resolve_pod(s, args["namespace"], v[1:])
                elif isinstance(v, str) and v.startswith("$"):
                    src, key = v[1:].split(".", 1)
                    args[k] = (seen.get(src) or {}).get(key, "")
            structured: Any = None
            t0 = time.perf_counter()
            try:
                res = await s.call_tool(tool, args)
                structured = res.model_dump(mode="json", by_alias=True).get("structuredContent")
                if isinstance(structured, dict):
                    seen[label] = structured
                ms = (time.perf_counter() - t0) * 1000
                body = text_of(res)
                row = {
                    "label": label,
                    "tool": tool,
                    "registered": tool in names,
                    "args": args,
                    "is_error": bool(res.is_error),
                    "ms": round(ms, 1),
                    "bytes": len(body.encode()),
                    "structured_bytes": structured_size(res),
                    "head": body[:240],
                }
            except Exception as e:  # protocol-level rejection (e.g. unknown tool)
                ms = (time.perf_counter() - t0) * 1000
                body = f"{type(e).__name__}: {e}"
                row = {
                    "label": label,
                    "tool": tool,
                    "registered": tool in names,
                    "args": args,
                    "is_error": True,
                    "ms": round(ms, 1),
                    "bytes": 0,
                    "structured_bytes": 0,
                    "head": body[:240],
                    "exception": True,
                }
            (out_dir / f"{label}.txt").write_text(body, encoding="utf-8")
            if structured is not None:
                (out_dir / f"{label}.json").write_text(
                    json.dumps(structured, indent=1), encoding="utf-8"
                )
            rows.append(row)
    summary = {
        "profile": profile,
        "tools": sorted(names),
        "tool_schema_bytes": len(tools_json),
        "calls": rows,
    }
    path = SPIKE / "evidence" / f"probe-{profile}.json"
    path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n== {profile}: {len(names)} tools, schema {len(tools_json)} B")
    for row in rows:
        flag = "ERR" if row["is_error"] else "ok "
        head = row["head"].replace("\n", " | ")[:110]
        sb = row["structured_bytes"]
        print(
            f"{flag} {row['label']:24} {row['ms']:7.1f}ms "
            f"text={row['bytes']:6}B json={sb:6}B  {head[:70]}"
        )


async def main() -> None:
    for profile in sys.argv[1:] or list(PROFILES):
        await run(profile)


if __name__ == "__main__":
    asyncio.run(main())

"""Check MCP probe output against the fixture oracle and independent kubectl output.

Run probe.py first. Calls kubectl with the spike's admin kubeconfig and the kind context,
never the default config.
Optional: --tokens counts tokens for table vs YAML samples via the Anthropic count_tokens API.
"""

from __future__ import annotations

import json
import subprocess
import sys

from mcp_env import CLUSTER, SPIKE

SAMPLES = SPIKE / "evidence" / "samples"

# Fixture oracle: what fixtures.yaml guarantees once pods settle.
ORACLE_DEPLOY = {
    ("shop", "web"): (3, 3),
    ("shop", "api"): (2, 2),
    ("shop", "checkout"): (2, 0),
    ("platform", "metrics-agent"): (1, 1),
    ("platform", "queue"): (1, 0),
}
ORACLE_READY_ENDPOINTS = {"web": 3, "checkout": 0, "legacy": 0}


def kubectl_json(*args: str) -> dict:
    out = subprocess.run(
        [
            "kubectl",
            "--kubeconfig",
            str(CLUSTER / "admin.kubeconfig"),
            "--context",
            "kind-kubescryer",
            *args,
            "-o",
            "json",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)


def items(profile: str, label: str) -> list[dict[str, object]]:
    """Items of the structuredContent JSON: what Pydantic AI actually hands the model."""
    data = json.loads((SAMPLES / profile / f"{label}.json").read_text(encoding="utf-8"))
    return data["items"]


def check(name: str, ok: bool, detail: str) -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
    return ok


def main() -> None:
    oracle_ok: list[bool] = []  # kubectl agrees with the fixture oracle (sanity of the cluster)
    mcp_ok: list[bool] = []  # MCP structured output agrees with the oracle
    # 1. Deployment readiness.
    for ns in ("shop", "platform"):
        mcp_rows = {str(r["Name"]): r for r in items("reader", f"deploy-{ns}")}
        kube = {d["metadata"]["name"]: d for d in kubectl_json("get", "deploy", "-n", ns)["items"]}
        for (o_ns, name), (want, avail) in ORACLE_DEPLOY.items():
            if o_ns != ns:
                continue
            oracle = f"{avail}/{want}"
            k = kube[name]
            k_ready = f"{k['status'].get('readyReplicas', 0)}/{k['spec']['replicas']}"
            oracle_ok.append(check(f"kubectl deploy {ns}/{name}", k_ready == oracle, k_ready))
            mcp_ready = mcp_rows[name]["Ready"]
            mcp_ok.append(
                check(f"MCP deploy {ns}/{name}", mcp_ready == oracle, f"{mcp_ready} vs {oracle}")
            )
    # 2. Ready endpoints per Service: EndpointSlice list vs conditions.ready from kubectl.
    slices = kubectl_json("get", "endpointslices", "-n", "shop")["items"]
    mcp_eps = {
        str(r["Name"]).rsplit("-", 1)[0]: str(r["Endpoints"])
        for r in items("reader", "epslice-shop")
    }
    for svc, want in ORACLE_READY_ENDPOINTS.items():
        sl = next(x for x in slices if x["metadata"]["labels"]["kubernetes.io/service-name"] == svc)
        k_ready = sum(1 for e in sl.get("endpoints") or [] if e.get("conditions", {}).get("ready"))
        oracle_ok.append(check(f"kubectl ready endpoints {svc}", k_ready == want, str(k_ready)))
        shown = mcp_eps[svc]
        shown_n = 0 if shown in ("<unset>", "<none>", "") else len(shown.split(","))
        mcp_ok.append(
            check(
                f"MCP EndpointSlice list, ready endpoints {svc}",
                shown_n == want,
                f"lists {shown_n} address(es), no readiness; oracle ready={want}",
            )
        )
    # 3. Resource requests in list output (what a ResourceAllocation view needs).
    table_json = json.dumps(items("reader", "deploy-shop"))
    yaml_json = json.dumps(items("reader-yaml", "deploy-shop"))
    mcp_ok.append(check("requests in table-mode list", "250m" in table_json, "api cpu 250m"))
    mcp_ok.append(
        check("requests in yaml-mode list", "250m" in yaml_json and "256Mi" in yaml_json, "api")
    )
    # 4. Pending reason via events.
    ev = (SAMPLES / "reader" / "events-platform.txt").read_text(encoding="utf-8")
    mcp_ok.append(
        check("MCP queue FailedScheduling event", "Insufficient cpu" in ev, "events_list platform")
    )
    # 5. Pagination: page 1 + page 2 = the full list, no duplicates.
    full = {str(i["Name"]) for i in items("reader", "pods-shop")}
    pages = [
        str(i["Name"]) for p in ("pods-shop-page1", "pods-shop-page2") for i in items("reader", p)
    ]
    mcp_ok.append(
        check(
            "MCP pagination", set(pages) == full and len(pages) == len(full), f"{len(pages)} pods"
        )
    )
    # 6. Ownership: owner in pod detail, not in list items.
    pod_get = (SAMPLES / "reader" / "pod-get.txt").read_text(encoding="utf-8")
    list_keys = set(items("reader", "pods-shop")[0])
    mcp_ok.append(check("MCP pod detail has ownerReferences", "ownerReferences" in pod_get, ""))
    mcp_ok.append(
        check(
            "MCP pod list items carry an owner",
            any("wner" in k for k in list_keys),
            str(sorted(list_keys)),
        )
    )
    print(f"\nkubectl vs oracle: {sum(oracle_ok)}/{len(oracle_ok)}")
    print(f"MCP vs oracle:     {sum(mcp_ok)}/{len(mcp_ok)}")

    if "--tokens" in sys.argv:
        count_tokens()


def count_tokens() -> None:
    import anthropic  # noqa: PLC0415

    client = anthropic.Anthropic()
    print(
        "\nTokens of the structuredContent JSON the model receives (claude-sonnet-5 count_tokens):"
    )
    for label in (
        "pods-shop",
        "deploy-shop",
        "epslice-shop",
        "events-platform",
        "deploy-get-checkout",
    ):
        row = []
        for prof in ("reader", "reader-yaml"):
            path = SAMPLES / prof / f"{label}.json"
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            text = json.dumps(json.loads(text), separators=(",", ":")) if text else "(none)"
            n = client.messages.count_tokens(
                model="claude-sonnet-5", messages=[{"role": "user", "content": text}]
            ).input_tokens
            row.append(f"{prof}={n}")
        print(f"  {label:20} " + "  ".join(row))


if __name__ == "__main__":
    main()

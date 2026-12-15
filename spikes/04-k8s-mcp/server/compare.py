"""Check MCP probe output against the fixture oracle and independent kubectl output.

Run probe.py first. Calls kubectl with the spike's admin kubeconfig and the kind context,
never the default config.
Optional: --tokens counts tokens for table vs YAML samples via the Anthropic count_tokens API.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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


def table(path: Path) -> list[dict[str, str]]:
    lines = [
        ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")
    ]
    header = lines[0].split()
    return [dict(zip(header, ln.split(), strict=False)) for ln in lines[1:]]


def check(name: str, ok: bool, detail: str) -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
    return ok


def main() -> None:
    results: list[bool] = []
    # 1. Deployment readiness from the MCP table vs oracle vs kubectl.
    for ns in ("shop", "platform"):
        mcp_rows = {r["NAME"]: r for r in table(SAMPLES / "reader" / f"deploy-{ns}.txt")}
        kube = {d["metadata"]["name"]: d for d in kubectl_json("get", "deploy", "-n", ns)["items"]}
        for (o_ns, name), (want, avail) in ORACLE_DEPLOY.items():
            if o_ns != ns:
                continue
            mcp_ready = mcp_rows[name]["READY"]
            k_status = kube[name]["status"]
            k_ready = f"{k_status.get('readyReplicas', 0)}/{kube[name]['spec']['replicas']}"
            oracle = f"{avail}/{want}"
            results.append(
                check(
                    f"deploy {ns}/{name}",
                    mcp_ready == k_ready == oracle,
                    f"mcp={mcp_ready} kubectl={k_ready} oracle={oracle}",
                )
            )
    # 2. Ready endpoints: the table ENDPOINTS column vs conditions.ready from kubectl.
    slices = kubectl_json("get", "endpointslices", "-n", "shop")["items"]
    mcp_eps = {
        r["NAME"].rsplit("-", 1)[0]: r["ENDPOINTS"]
        for r in table(SAMPLES / "reader" / "epslice-shop.txt")
    }
    for svc, want in ORACLE_READY_ENDPOINTS.items():
        sl = next(s for s in slices if s["metadata"]["labels"]["kubernetes.io/service-name"] == svc)
        k_ready = sum(1 for e in sl.get("endpoints") or [] if e.get("conditions", {}).get("ready"))
        shown = mcp_eps[svc]
        shown_n = 0 if shown == "<unset>" else len(shown.split(","))
        results.append(
            check(
                f"ready endpoints {svc} (kubectl)",
                k_ready == want,
                f"kubectl={k_ready} oracle={want}",
            )
        )
        results.append(
            check(
                f"ready endpoints {svc} (MCP table)",
                shown_n == want,
                f"table lists {shown_n} address(es); oracle ready={want}",
            )
        )
    # 3. Resource requests: present in table output? present in YAML output?
    table_text = (SAMPLES / "reader" / "deploy-shop.txt").read_text(encoding="utf-8")
    yaml_text = (SAMPLES / "reader-yaml" / "deploy-shop.txt").read_text(encoding="utf-8")
    results.append(
        check("requests visible in table list", "250m" in table_text, "looked for api cpu 250m")
    )
    results.append(
        check(
            "requests visible in YAML list",
            "250m" in yaml_text and "256Mi" in yaml_text,
            "api requests cpu 250m / memory 256Mi",
        )
    )
    # 4. Pending reason: FailedScheduling event for queue.
    ev = (SAMPLES / "reader" / "events-platform.txt").read_text(encoding="utf-8")
    results.append(
        check(
            "queue FailedScheduling event",
            "FailedScheduling" in ev and "Insufficient cpu" in ev,
            "events_list platform",
        )
    )
    print(f"\n{sum(results)}/{len(results)} checks pass")

    if "--tokens" in sys.argv:
        count_tokens()


def count_tokens() -> None:
    import anthropic  # noqa: PLC0415

    client = anthropic.Anthropic()
    print("\nTokens (claude-sonnet-5 count_tokens, sample alone in a user message):")
    for label in (
        "pods-shop",
        "deploy-shop",
        "epslice-shop",
        "events-platform",
        "deploy-get-checkout",
    ):
        row = []
        for prof in ("reader", "reader-yaml"):
            text = (SAMPLES / prof / f"{label}.txt").read_text(encoding="utf-8")
            n = client.messages.count_tokens(
                model="claude-sonnet-5", messages=[{"role": "user", "content": text}]
            ).input_tokens
            row.append(f"{prof}={n}")
        print(f"  {label:20} " + "  ".join(row))


if __name__ == "__main__":
    main()

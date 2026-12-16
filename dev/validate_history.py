"""Read usage history from a live cluster as each identity, and compare it with the cluster itself.

Needs a cluster with Prometheus that has been up for a few minutes. Reads only; no model is called.

    cd server
    uv run python ../dev/validate_history.py --admin ADMIN.kubeconfig --context NAME \
        --readonly READONLY.kubeconfig --scoped SCOPED.kubeconfig
"""

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, cast, get_args
from urllib.parse import quote

from kubescryer.cluster import history
from kubescryer.cluster.client import Json, KubeError
from kubescryer.cluster.quantity import parse
from kubescryer.cluster.registry import ClusterRegistry, read_context
from kubescryer.cluster.session import ClusterSession
from kubescryer.config import Settings

HIDDEN = "restricted"
MEASURES: tuple[history.Measure, ...] = get_args(history.Measure.__value__)
GROUPS: tuple[history.GroupBy, ...] = get_args(history.GroupBy.__value__)


class Checks:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, ok: bool, what: str) -> None:
        self.failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {what}")


class Admin:
    def __init__(self, kubeconfig: str, context: str) -> None:
        self._base = ["kubectl", "--kubeconfig", kubeconfig, "--context", context]

    def get(self, *args: str) -> Json:
        command = [*self._base, "get", *args]
        done = subprocess.run(command, capture_output=True, text=True, check=True, encoding="utf-8")
        return cast(Json, json.loads(done.stdout))

    def prometheus(self, address: str, promql: str) -> list[Json]:
        namespace, service = address.split("/")
        path = f"/api/v1/namespaces/{namespace}/services/{service}/proxy/api/v1/query"
        answer = self.get("--raw", f"{path}?query={quote(promql)}")
        return cast(list[Json], answer["data"]["result"])


def found(result: Json, key: str) -> set[str]:
    return {str(s.get(key)) for s in cast(list[Json], result["series"])}


async def everything(session: ClusterSession, checks: Checks, name: str) -> dict[str, Json]:
    """Every measure in every grouping. Returns the answers by measure, grouped by namespace."""
    by_namespace: dict[str, Json] = {}
    for measure in MEASURES:
        for group_by in GROUPS:
            result, _ = await history.read(
                session, measure, namespace=None, group_by=group_by, minutes=30, top=10
            )
            checks.check(
                bool(result["series"]),
                f"{name}: {measure} by {group_by}: {result['series_found']} series, "
                f"{len(json.dumps(result)):,} characters",
            )
            by_namespace[measure] = result
    return by_namespace


async def run(args: argparse.Namespace) -> int:
    checks, admin, work = Checks(), Admin(args.admin, args.context), Path(args.work)
    registry = ClusterRegistry(work / "clusters")

    def session(path: str, name: str) -> ClusterSession:
        cluster = registry.add(read_context(Path(path).resolve()), name)
        return ClusterSession(cluster, Settings().mcp_binary, work / "mcp")

    full, scoped = session(args.readonly, "readonly"), session(args.scoped, "scoped")
    address = str(full.cluster.prometheus)

    hidden = admin.prometheus(address, f'kube_pod_info{{namespace="{HIDDEN}"}}')
    checks.check(bool(hidden), f"Prometheus itself does know about {HIDDEN}")
    seen = await everything(full, checks, "readonly")
    limited = await everything(scoped, checks, "scoped")
    checks.check(HIDDEN in found(seen["cpu"], "namespace"), f"readonly sees {HIDDEN}")
    for measure, result in limited.items():
        checks.check(HIDDEN not in json.dumps(result), f"scoped never sees {HIDDEN}: {measure}")
    result, parts = await history.read(scoped, "cpu", namespace=HIDDEN)
    checks.check(
        not result["series"] and parts[0][0].unreadable == (HIDDEN,), f"{HIDDEN} is a reported gap"
    )

    # Names must match what the live tools call the same workload.
    deployments = admin.get("deployments", "-n", "shop", "-o", "json")["items"]
    names = {str(d["metadata"]["name"]) for d in deployments}
    for name in sorted(names):
        result, _ = await history.read(full, "memory", namespace="shop", name=name, minutes=15)
        if not result["series"]:
            checks.check(False, f"shop/{name} has memory history under its own name")
    checks.check(True, f"looked up all {len(names)} shop deployments by name")

    # The whole namespace for memory, but only the steady load generator for CPU: every ten minutes
    # traffic-burst triples the namespace's CPU, and a 4 minute average then trails the live value.
    usage = admin.get("--raw", "/apis/metrics.k8s.io/v1beta1/namespaces/shop/pods")["items"]

    def live_usage(resource: str, pod: str = "") -> float:
        containers = [
            c for p in usage if str(p["metadata"]["name"]).startswith(pod) for c in p["containers"]
        ]
        return sum(float(parse(c["usage"][resource]) or 0) for c in containers)

    memory, _ = await history.read(
        full, "memory", namespace="shop", group_by="namespace", minutes=5
    )
    cpu, _ = await history.read(full, "cpu", namespace="shop", name="pinned-load", minutes=5)
    for result, what, now in (
        (memory, "shop", live_usage("memory") / 2**20),
        (cpu, "pinned-load", live_usage("cpu", "pinned-load-") * 1000),
    ):
        latest = cast(list[Json], result["series"])[0]["latest"]
        checks.check(
            abs(latest - now) <= 0.25 * now,
            f"{what} {result['measure']}: {latest} {result['unit']} in history, {now:.0f} live",
        )

    result, _ = await history.read(full, "available_replicas", namespace="shop", top=10, minutes=5)
    live = {
        str(d["metadata"]["name"]): d["status"].get("availableReplicas", 0) for d in deployments
    }
    wrong = {
        s["workload"]: (s["latest"], live[s["workload"]])
        for s in cast(list[Json], result["series"])
        if s["workload"] in live and s["latest"] != live[s["workload"]]
    }
    checks.check(len(wrong) <= 1, f"latest replicas match kubectl (history, now): {wrong or 'all'}")

    pods = admin.get("pods", "-n", "chaos", "-l", "app=crashloop", "-o", "json")["items"]
    live_restarts = sum(int(c["restartCount"]) for c in pods[0]["status"]["containerStatuses"])
    result, _ = await history.read(
        full, "restarts", namespace="chaos", name="crashloop", minutes=24 * 60
    )
    total = cast(list[Json], result["series"])[0]["total"] if result["series"] else None
    checks.check(
        total is not None and live_restarts - 2 <= total <= live_restarts,
        f"crashloop restarts: {total} in history, {live_restarts} on the pod",
    )

    try:
        for verb in ("POST", "GET"):
            path = "/api/v1/namespaces/platform/services/prometheus-operated:9090/proxy/-/healthy"
            answer: Any = await cast(Any, scoped.api)._http.request(verb, path)
            wanted = 403 if verb == "POST" else 200
            checks.check(answer.status_code == wanted, f"scoped {verb} gives {answer.status_code}")
    finally:
        await full.api.close()
        await scoped.api.close()
    return checks.failed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("admin", "context", "readonly", "scoped"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    try:
        # The copies of the kubeconfigs hold tokens, so they must not outlive the run.
        with tempfile.TemporaryDirectory() as work:
            args.work = work
            failed = asyncio.run(run(args))
    except KubeError as e:
        sys.exit(f"FAIL {e}")
    sys.exit(f"{failed} failed" if failed else 0)


if __name__ == "__main__":
    main()

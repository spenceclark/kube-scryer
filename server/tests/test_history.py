"""Usage over time: what is asked of Prometheus, and how its answers are read."""

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from kubescryer.cluster import history
from kubescryer.cluster.client import KubeError
from kubescryer.cluster.history import MAX_POINTS, QUERIES, build, window
from kubescryer.cluster.identity import manifests
from kubescryer.cluster.registry import (
    Cluster,
    ClusterError,
    ClusterRegistry,
    kubeconfig_text,
    read_context,
)
from kubescryer.cluster.session import HISTORY_CONFIG, ClusterSession
from kubescryer.tools import RunDeps
from pydantic_ai.exceptions import ToolFailed

from tests.fake_cluster import FakeCluster
from tests.test_cluster import call

PROMETHEUS = "platform/prometheus-operated:9090"
NOW = datetime(2026, 1, 1, 12, 0, 30, tzinfo=UTC)
NOON = int(datetime(2026, 1, 1, 12, 0, tzinfo=UTC).timestamp())
SCOPED = {"shop", "chaos"}
type Json = dict[str, Any]


class FakePrometheus:
    """Stands in for the MCP server: records the queries and answers with `result`."""

    def __init__(self) -> None:
        self.calls: list[Json] = []
        self.result: list[Json] = []
        self.error: str | None = None

    async def direct_call_tool(self, name: str, arguments: Json) -> Json:
        assert name == "execute_range_query"
        self.calls.append(arguments)
        if self.error:
            raise ToolFailed(self.error)
        return {"resultType": "matrix", **({"result": self.result} if self.result else {})}


@pytest.fixture
def prometheus(monkeypatch: pytest.MonkeyPatch) -> FakePrometheus:
    fake = FakePrometheus()

    @asynccontextmanager
    async def mcp(_self: ClusterSession, *, history: bool = False) -> AsyncGenerator[Any]:
        assert history
        yield fake

    monkeypatch.setattr(ClusterSession, "mcp", mcp)
    return fake


async def test_the_tool_keeps_to_the_scope_and_reports_gaps(prometheus: FakePrometheus) -> None:
    prometheus.result = [series("shop", "web", (NOON, 5))]
    deps = RunDeps(session(SCOPED), None)
    result = await call(deps, "usage_history", measure="cpu", minutes=10**9)
    assert result["coverage"] == {"complete": False, "unreadable_namespaces": ["restricted"]}
    assert deps.warnings == ["No access to pods in: restricted"]
    prometheus.calls.clear()
    chosen = RunDeps(session(None), "shop")
    refused = await call(chosen, "usage_history", measure="cpu", namespace="chaos")
    assert refused["status"] == 403
    assert prometheus.calls == []
    await call(chosen, "usage_history", measure="cpu")
    assert 'namespace=~"shop"' in prometheus.calls[0]["query"]


async def test_a_cluster_without_history_is_not_missing_data(prometheus: FakePrometheus) -> None:
    deps = RunDeps(FakeCluster(None).session(cluster(prometheus=None)), None)
    result = await call(deps, "usage_history", measure="cpu")
    assert "No Prometheus" in result["error"]
    assert deps.warnings == []
    assert prometheus.calls == []


def cluster(**changes: Any) -> Cluster:
    values: Json = {
        "name": "demo",
        "server": "https://k8s.test",
        "token": "t",
        "prometheus": PROMETHEUS,
        "path": Path("none"),
    }
    return Cluster(**(values | changes))


def session(readable: set[str] | None) -> ClusterSession:
    return FakeCluster(readable).session(cluster())


def series(namespace: str, workload: str, *values: tuple[int, float]) -> Json:
    return {
        "metric": {"namespace": namespace, "workload": workload, "pod": f"{workload}-1"},
        "values": [[at, str(v)] for at, v in values],
    }


async def test_only_readable_namespaces_are_asked_about(prometheus: FakePrometheus) -> None:
    # Prometheus would answer for `restricted` too; nothing but the query keeps it out.
    prometheus.result = [series("shop", "web", (NOON, 5)), series("restricted", "vault", (NOON, 9))]
    result, parts = await history.read(session(SCOPED), "cpu", namespace=None, now=NOW)
    (asked,) = [c["query"] for c in prometheus.calls]
    assert asked.count('namespace=~"chaos|shop"') == 2  # the usage, and who owns the pods
    assert "restricted" not in asked
    assert [s["workload"] for s in result["series"]] == ["web"]
    assert parts[0][0].unreadable == ("restricted",)


async def test_a_forbidden_namespace_is_not_queried(prometheus: FakePrometheus) -> None:
    result, parts = await history.read(session(SCOPED), "cpu", namespace="restricted", now=NOW)
    assert prometheus.calls == []
    assert result["series"] == []
    assert parts[0][0].unreadable == ("restricted",)


@pytest.mark.parametrize("measure", QUERIES)
@pytest.mark.parametrize("group_by", ["workload", "pod", "namespace"])
def test_every_selector_names_its_namespaces(measure: str, group_by: str) -> None:
    for query in QUERIES[measure]:
        promql = build(query, group_by, ("shop",), 300)
        selectors = promql.replace("{8,}", "").count("{")
        assert selectors == promql.count('{namespace=~"shop"')
        assert build(query, group_by, None, 300).count('{namespace!=""') == selectors
        for bad in ((), ('x"} or up{a="',), ("a|b",)):
            with pytest.raises(ValueError):
                build(query, group_by, bad, 300)


async def test_a_name_never_reaches_the_query(prometheus: FakePrometheus) -> None:
    name = 'web"} or {namespace="restricted'
    await history.read(session(SCOPED), "memory", namespace="shop", name=name, now=NOW)
    assert "restricted" not in prometheus.calls[0]["query"]


async def test_missing_samples_are_null_and_dated_not_zero(prometheus: FakePrometheus) -> None:
    prometheus.result = [series("shop", "web", (NOON - 120, 10), (NOON, 30.4))]
    result, _ = await history.read(session(None), "memory", namespace="shop", minutes=5, now=NOW)
    (row,) = result["series"]
    assert row["values"] == [None, None, None, 10, None, 30]
    assert len(result["labels_utc"]) == len(row["values"])
    assert result["labels_utc"][-1] == "12:00"
    assert (row["lowest"], row["average"], row["peak"], row["latest"]) == (10, 20, 30, 30)
    assert row["first"] == 10
    assert row["peak_at"] == "2026-01-01T12:00:00Z"
    assert result["no_samples_before"] == "2026-01-01T11:58:00Z"


async def test_restarts_are_counted_and_ranked_by_total(prometheus: FakePrometheus) -> None:
    prometheus.result = [
        series("shop", "burst", (NOON, 3.02)),
        series("shop", "steady", (NOON - 120, 2.01), (NOON, 1.99)),
    ]
    result, _ = await history.read(session(None), "restarts", namespace="shop", top=1, now=NOW)
    assert [(s["workload"], s["total"]) for s in result["series"]] == [("steady", 4)]
    assert (result["series_found"], result["series_omitted"]) == (2, 1)


async def test_a_metric_nobody_collects_is_an_error_not_an_empty_chart(
    prometheus: FakePrometheus,
) -> None:
    prometheus.error = 'metric "kube_pod_owner" does not exist in the metrics backend'
    with pytest.raises(KubeError, match="does not collect"):
        await history.read(session(None), "cpu", namespace=None, now=NOW)
    prometheus.error = "Post https://k8s.test/api: 403 Forbidden"
    with pytest.raises(KubeError, match="not allowed") as failure:
        await history.read(session(None), "cpu", namespace=None, now=NOW)
    assert "k8s.test" not in str(failure.value)


async def test_without_prometheus_the_tool_says_so(prometheus: FakePrometheus) -> None:
    plain = FakeCluster(None).session(cluster(prometheus=None))
    with pytest.raises(KubeError, match="No Prometheus"):
        await history.read(plain, "cpu", namespace=None)
    assert prometheus.calls == []


@pytest.mark.parametrize("minutes", [0, 5, 60, 47 * 7, 24 * 60, 10**6])
def test_the_window_is_bounded(minutes: int) -> None:
    span = window(minutes, NOW)
    assert span.points <= MAX_POINTS + 1
    assert span.step >= 60
    assert 0 <= NOW.timestamp() - span.times[-1] < 60  # a long period must not hide the last hour


def test_the_prometheus_address_survives_registration(tmp_path: Path) -> None:
    source = tmp_path / "in.kubeconfig"
    source.write_text(kubeconfig_text(cluster()), encoding="utf-8")
    added = ClusterRegistry(tmp_path / "clusters").add(read_context(source))
    again = read_context(added.path)
    assert again.prometheus == PROMETHEUS
    assert again.prometheus_url == (
        "https://k8s.test/api/v1/namespaces/platform/services/prometheus-operated:9090/proxy"
    )
    source.write_text(kubeconfig_text(cluster(prometheus="x/y'\nz:1")), encoding="utf-8")
    with pytest.raises(ClusterError):
        read_context(source)


def test_the_identity_may_only_get_that_one_service() -> None:
    assert "proxy" not in json.dumps(manifests([]))
    rules = [r for m in manifests([], prometheus=PROMETHEUS) for r in m.get("rules", [])]
    (rule,) = [r for r in rules if "services/proxy" in r["resources"]]
    assert rule["verbs"] == ["get"]
    assert rule["resourceNames"] == ["prometheus-operated:9090"]


def test_the_demo_cluster_grants_the_address_it_advertises() -> None:
    demo = Path(__file__).parents[2] / "infra" / "demo-cluster"
    objects = yaml.safe_load_all((demo / "k8s/_cluster/rbac.yaml").read_text(encoding="utf-8"))
    (role,) = [
        o for o in objects if o["metadata"]["name"] == "kubescryer-prometheus" and "rules" in o
    ]
    address = f"{role['metadata']['namespace']}/{role['rules'][0]['resourceNames'][0]}"
    assert address == PROMETHEUS
    for file in (demo / "platform/rbac.tf", demo.parents[1] / "dev/kind-up.sh"):
        assert address in file.read_text(encoding="utf-8")


def test_the_history_server_can_only_read_prometheus() -> None:
    assert "read_only = true" in HISTORY_CONFIG
    assert 'toolsets = ["observability/metrics"]' in HISTORY_CONFIG
    assert "alertmanager" not in HISTORY_CONFIG

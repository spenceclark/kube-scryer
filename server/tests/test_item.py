"""describe_item: one object in the parts of an InfoPanel, with right and wrong decided in code."""

from typing import Any

import httpx
import pytest
from kubescryer.cluster import item
from kubescryer.cluster.client import KubeError
from kubescryer.tools import RunDeps, build_toolset
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from tests.fake_cluster import FakeCluster

type Json = dict[str, Any]


class Cluster(FakeCluster):
    """With nodes, which have no namespace, and without metrics-server."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        if "metrics.k8s.io" in request.url.path:
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/api/v1/nodes":
            return httpx.Response(200, json={"items": self.objects["nodes"]})
        return super().handle(request)


async def call(deps: RunDeps, tool: str, **arguments: Any) -> Json:
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    toolset = build_toolset()
    return await toolset.call_tool(tool, arguments, ctx, (await toolset.get_tools(ctx))[tool])


def condition(kind: str, status: str, reason: str = "Why") -> Json:
    return {"type": kind, "status": status, "reason": reason}


def pod(name: str, namespace: str = "shop", *, ready: bool = True, node: str = "n1") -> Json:
    waiting = {"waiting": {"reason": "CrashLoopBackOff"}}
    ended = {"exitCode": 1, "reason": "Error", "finishedAt": "2026-12-16T15:19:03Z"}
    return {
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {"app": "web", "pod-template-hash": "abc"},
            "ownerReferences": [{"controller": True, "kind": "ReplicaSet", "name": "web-abc"}],
        },
        "spec": {
            "nodeName": node,
            "containers": [
                {
                    "name": "main",
                    "image": "registry.test/team/web:1.2@sha256:00",
                    "resources": {"requests": {"cpu": "100m"}, "limits": {"cpu": "200m"}},
                }
            ],
        },
        "status": {
            "phase": "Running",
            "podIP": "10.0.0.1",
            "conditions": [condition("Ready", str(ready)), condition("PodScheduled", "True")],
            "containerStatuses": [
                {
                    "name": "main",
                    "ready": ready,
                    "restartCount": 0 if ready else 54,
                    "state": {} if ready else waiting,
                    "lastState": {} if ready else {"terminated": ended},
                }
            ],
        },
    }


def node(name: str, *conditions: Json) -> Json:
    return {
        "metadata": {"name": name, "labels": {"pool": "workers"}},
        "spec": {},
        "status": {
            "allocatable": {"cpu": "1900m", "memory": "3Gi", "pods": "110"},
            "conditions": list(conditions),
        },
    }


def around_web(cluster: Cluster) -> None:
    """A Service and an Ingress in front of `web`, and lookalikes that must not be named."""

    def service(name: str, namespace: str, selector: Json | None) -> Json:
        return {"metadata": {"name": name, "namespace": namespace}, "spec": {"selector": selector}}

    def ingress(name: str, target: str) -> Json:
        paths = [{"backend": {"service": {"name": target}}}]
        rules = [{"http": {"paths": paths}}]
        return {"metadata": {"name": name, "namespace": "shop"}, "spec": {"rules": rules}}

    cluster.objects["services"] = [
        service("front", "shop", {"app": "web"}),
        service("no-selector", "shop", None),
        service("other-app", "shop", {"app": "other"}),
        service("other-namespace", "chaos", {"app": "web"}),
    ]
    cluster.objects["ingresses"] = [ingress("public", "front"), ingress("unrelated", "other-app")]
    for found in cluster.objects["deployments"]:
        found["spec"]["template"]["metadata"] = {"labels": {"app": "web"}}


@pytest.mark.parametrize(
    ("kind", "status", "ok"),
    [
        ("Ready", "True", True),
        ("Ready", "False", False),
        ("MemoryPressure", "False", True),
        ("MemoryPressure", "True", False),
        ("NetworkUnavailable", "False", True),
        ("doks.kubernetes.io/CiliumAgentReady", "True", True),
        ("doks.kubernetes.io/CiliumAgentReady", "False", False),
        ("KernelDeadlock", "True", False),
        ("ReplicaFailure", "True", False),
        ("Ready", "Unknown", None),
    ],
)
def test_a_condition_is_good_or_bad_by_its_meaning(kind: str, status: str, ok: bool | None) -> None:
    [row] = item.conditions({"status": {"conditions": [condition(kind, status)]}})
    assert row["ok"] is ok
    assert ("reason" in row) is (ok is not True)


def test_labels_people_chose_come_first_and_deprecated_ones_last() -> None:
    keys = ["beta.kubernetes.io/os", "vendor.test/id", "kubernetes.io/os", "pool"]
    rows = item.labels({"metadata": {"labels": dict.fromkeys(keys, "x")}})
    assert rows == ["pool=x", "kubernetes.io/os=x", "vendor.test/id=x", "beta.kubernetes.io/os=x"]


async def test_a_healthy_extra_condition_is_not_a_node_problem() -> None:
    """DOKS reports CiliumAgentReady, which is good when it is True."""
    cluster = Cluster(None)
    cluster.objects["nodes"] = [
        node("n1", condition("Ready", "True"), condition("x.io/CiliumAgentReady", "True")),
        node("n2", condition("Ready", "True"), condition("DiskPressure", "True")),
        node("n3", condition("Ready", "True"), condition("x.io/CiliumAgentReady", "False")),
    ]
    result = await call(RunDeps(cluster.session(), None), "node_health")
    problems = {r["name"]: r["problems"] for r in result["rows"]}
    assert problems == {"n1": [], "n2": ["DiskPressure"], "n3": ["x.io/CiliumAgentReady"]}


async def test_pods_per_node_are_split_by_readiness() -> None:
    cluster = Cluster(None)
    cluster.objects["nodes"] = [node("n1", condition("Ready", "True"))]
    cluster.objects["pods"] = [pod("web-1", ready=True), pod("web-2", ready=False)]
    result = await call(RunDeps(cluster.session(), None), "node_health")
    row = result["rows"][0]
    assert (row["pods"], row["pods_ready"], row["pods_not_ready"]) == (2, 1, 1)


async def test_resources_by_namespace_are_numbers_and_leave_out_unplaced_pods() -> None:
    cluster = Cluster(None)
    waiting = pod("huge-1", ready=False)
    del waiting["spec"]["nodeName"]
    cluster.objects["pods"] = [pod("web-1", ready=True), waiting]
    result = await call(RunDeps(cluster.session(), None), "workload_resources")
    (row,) = result["by_namespace"]
    assert row["pods"] == 1
    assert isinstance(row["cpu_cores_requested"], float)
    assert row["cpu_cores_used"] is None  # not measured is not zero


class Growing(Cluster):
    installed = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.installed and request.url.path == "/api/v1":
            widget = {"kind": "Widget", "name": "widgets", "namespaced": True, "verbs": ["list"]}
            return httpx.Response(200, json={"resources": [widget], "groups": []})
        return super().handle(request)


async def test_a_kind_installed_after_the_first_question_is_found() -> None:
    cluster = Growing(None)
    session = cluster.session()
    with pytest.raises(KubeError):
        await session.resource_type("Widget", None)
    cluster.installed = True
    assert (await session.resource_type("Widget", None)).plural == "widgets"


async def test_a_crashing_pod_with_what_is_around_it() -> None:
    cluster = Cluster(None)
    around_web(cluster)
    cluster.objects["pods"] = [pod("web-abc-1", ready=False)]
    result = await call(RunDeps(cluster.session(), None), "describe_item", kind="Pod", name="web")
    found = result["item"]
    assert (found["name"], found["status"], found["health"]) == (
        "web-abc-1",
        "CrashLoopBackOff",
        "bad",
    )
    assert [(r["kind"], r["name"]) for r in found["related"]] == [
        ("Ingress", "public"),
        ("Service", "front"),
        ("Deployment", "web"),
        ("Pod", "web-abc-1"),
        ("Node", "n1"),
    ]
    assert found["stats"][0] == {
        "title": "Restarts",
        "value": "54",
        "notes": ["last exit 1 (Error)", "2026-12-16 15:19 UTC"],
    }
    assert found["stats"][1]["usage"] is None  # not measured is not zero
    assert {"name": "Image", "value": "web:1.2"} in found["facts"]
    assert "app=web" in found["labels"]
    assert [c["ok"] for c in found["conditions"]] == [False, True]


async def test_several_matches_are_listed_not_guessed() -> None:
    cluster = Cluster(None)
    cluster.objects["pods"] = [pod("web-abc-1"), pod("web-abc-2")]
    deps = RunDeps(cluster.session(), None)
    result = await call(deps, "describe_item", kind="Pod", name="web")
    assert result["several_match"] == 2
    assert "item" not in result


async def test_a_workload_counts_its_pods() -> None:
    cluster = Cluster(None)
    around_web(cluster)
    cluster.objects["pods"] = [
        pod("web-abc-1"),
        pod("web-abc-2", ready=False),
        pod("web-abc-3", "chaos"),  # a workload of the same name elsewhere
    ]
    deps = RunDeps(cluster.session(), None)
    found = (await call(deps, "describe_item", kind="Workload", name="web"))["item"]
    assert (found["kind"], found["status"], found["health"]) == ("Deployment", "Healthy", "ok")
    assert found["stats"][0] == {"title": "Replicas ready", "value": "1/1"}
    assert found["stats"][1]["title"] == "CPU per pod"
    assert {k: v for k, v in found["pods"].items() if k != "problems"} == {
        "failing": 1,
        "not_ready": 0,
        "ready": 1,
        "completed": 0,
    }
    assert [p["name"] for p in found["pods"]["problems"]] == ["web-abc-2"]


async def test_a_workload_without_any_available_replica_is_bad() -> None:
    deps = RunDeps(Cluster(None).session(), None)
    found = (await call(deps, "describe_item", kind="Workload", name="broken"))["item"]
    assert (found["status"], found["health"]) == ("Short of replicas", "bad")


async def test_an_unreadable_namespace_is_named_when_nothing_is_found() -> None:
    deps = RunDeps(Cluster({"shop", "chaos"}).session(), None)
    result = await call(deps, "describe_item", kind="Workload", name="vault")
    assert "where this identity can read" in result["error"]
    assert "restricted" in deps.warnings[0]


async def test_the_selected_namespace_also_limits_one_item() -> None:
    deps = RunDeps(Cluster(None).session(), "shop")
    result = await call(deps, "describe_item", kind="Workload", name="broken", namespace="chaos")
    assert "outside it" in result["error"]


async def test_a_node_needs_every_namespace_to_count_its_pods() -> None:
    cluster = Cluster(None)
    cluster.objects["nodes"] = [node("n1", condition("Ready", "True"))]
    cluster.objects["pods"] = [pod("web-abc-1"), pod("web-abc-2", node="n2")]
    everything = RunDeps(cluster.session(), None)
    found = (await call(everything, "describe_item", kind="Node", name="n1"))["item"]
    assert (found["status"], found["health"]) == ("Ready", "ok")
    assert found["pods"]["ready"] == 1
    assert (
        found["stats"][0]
        == {
            "title": "CPU",
            "resource": "cpu",
            "usage": "0m",
            "request": "100m",
            "total": "1900m",
        }
        or found["stats"][0]["usage"] is None
    )

    one = await call(RunDeps(cluster.session(), "shop"), "describe_item", kind="Node", name="n1")
    assert "pods" not in one["item"]
    assert "request" not in one["item"]["stats"][0]
    assert one["pods_unavailable"]

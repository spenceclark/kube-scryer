"""Access checks and tools against a cluster double. The partial-access cases matter most."""

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any

import pytest
from kubescryer.agent import USAGE_LIMITS, build_agent
from kubescryer.cluster import views
from kubescryer.cluster.client import KubeError
from kubescryer.cluster.identity import manifests, manifests_text
from kubescryer.cluster.quantity import format_cpu, format_memory, parse
from kubescryer.cluster.redact import document, text
from kubescryer.cluster.session import MCP_CONFIG, ClusterSession
from kubescryer.tools import LOOKUP_BUDGET, RunDeps, build_toolset
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage

from tests.fake_cluster import READ, FakeCluster, deployment

SCOPED = {"shop", "chaos"}


async def call(deps: RunDeps, tool: str, **arguments: Any) -> dict[str, Any]:
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    toolset = build_toolset()
    return await toolset.call_tool(tool, arguments, ctx, (await toolset.get_tools(ctx))[tool])


async def test_scoped_identity_reads_each_namespace_and_names_the_gap() -> None:
    cluster = FakeCluster(SCOPED)
    deps = RunDeps(cluster.session(), None)
    result = await call(deps, "workload_health", show="short_of_replicas")
    assert [r["name"] for r in result["rows"]] == ["broken"]
    assert result["coverage"] == {"complete": False, "unreadable_namespaces": ["restricted"]}
    assert deps.warnings == [
        "No access to deployments, statefulsets, daemonsets, jobs in: restricted"
    ]
    # The silent-partial-result trap: a cluster-wide list is never even attempted.
    assert cluster.lists
    assert all("/namespaces/" in path for path in cluster.lists)
    assert not any("restricted" in path for path in cluster.lists)


async def test_cluster_wide_identity_reads_everything_at_once() -> None:
    cluster = FakeCluster(None)
    deps = RunDeps(cluster.session(), None)
    result = await call(deps, "workload_health", show="short_of_replicas")
    assert {r["name"] for r in result["rows"]} == {"broken", "vault"}
    assert result["coverage"] == {"complete": True}
    assert deps.warnings == []
    assert "/apis/apps/v1/deployments" in cluster.lists


async def test_the_selected_namespace_cannot_be_left() -> None:
    cluster = FakeCluster(None)
    deps = RunDeps(cluster.session(), "shop")
    assert [r["name"] for r in (await call(deps, "workload_health", show="all"))["rows"]] == ["web"]
    refused = await call(deps, "list_pods", namespace="chaos")
    assert refused["status"] == 403
    assert "outside it" in refused["error"]
    assert not any("chaos" in path for path in cluster.lists)


async def test_unreadable_selected_namespace_is_not_reported_as_empty() -> None:
    deps = RunDeps(FakeCluster(SCOPED).session(), "restricted")
    result = await call(deps, "list_pods")
    assert result["coverage"]["nothing_was_readable"] is True
    assert result["coverage"]["unreadable_namespaces"] == ["restricted"]


SECRET: dict[str, Any] = {
    "kind": "Secret",
    "type": "Opaque",
    "metadata": {
        "name": "db",
        "namespace": "shop",
        "annotations": {
            "kubectl.kubernetes.io/last-applied-configuration": '{"data":{"pw":"aHVudGVyMg=="}}',
            "note": "hunter2",
        },
    },
    "data": {"pw": "aHVudGVyMg=="},
    "stringData": {"user": "hunter2"},
}


@pytest.mark.parametrize("kind", ["Secret", "secrets"])
async def test_secret_values_never_leave_even_when_rbac_allows_them(kind: str) -> None:
    cluster = FakeCluster(None)
    cluster.reads_secrets = True
    cluster.objects["secrets"] = [SECRET]
    deps = RunDeps(cluster.session(), None)
    listed = await call(deps, "list_resources", kind=kind)
    one = await call(deps, "get_resource", kind=kind, name="db", namespace="shop")
    for row in (listed["rows"][0], one["object"]):
        assert (row["name"], row["type"], row["keys"]) == ("db", "Opaque", ["pw", "user"])
    for result in (listed, one):
        assert "hunter2" not in json.dumps(result)
        assert "aHVudGVyMg" not in json.dumps(result)


async def test_secrets_follow_rbac_when_it_forbids_them() -> None:
    cluster = FakeCluster(None)
    cluster.objects["secrets"] = [SECRET]
    deps = RunDeps(cluster.session(), "shop")
    listed = await call(deps, "list_resources", kind="Secret")
    assert listed["total"] == 0
    assert listed["coverage"]["unreadable_namespaces"] == ["shop"]
    assert (await call(deps, "get_resource", kind="Secret", name="db"))["status"] == 403


def test_the_mcp_server_still_may_not_return_secrets() -> None:
    assert MCP_CONFIG.count("[[denied_resources]]") == 1
    assert 'kind = "Secret"' in MCP_CONFIG


def test_credentials_in_a_configmap_are_hidden() -> None:
    key = "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----"
    data = {"DB_PASSWORD": "hunter2", "LOG_LEVEL": "debug", "app.yaml": "token: hunter2", "k": key}
    shown = document({"kind": "ConfigMap", "data": data})["data"]
    assert shown["LOG_LEVEL"] == "debug"
    assert "hunter2" not in json.dumps(shown)
    assert "MIIabc" not in json.dumps(shown)


@pytest.mark.parametrize(
    "rule",
    [
        {"apiGroups": ["apps"], "resources": ["deployments"], "verbs": [*READ, "patch"]},
        {"apiGroups": [""], "resources": ["secrets"], "verbs": ["get"]},
        {"apiGroups": ["*"], "resources": ["*"], "verbs": ["*"]},
    ],
)
async def test_identities_that_can_do_more_are_reported_not_refused(rule: dict[str, Any]) -> None:
    cluster = FakeCluster(None)
    cluster.rules.append(rule)
    assert await cluster.session().excess()


async def test_read_only_identity_has_nothing_to_report() -> None:
    cluster = FakeCluster(SCOPED)
    cluster.rules.append(
        {
            "apiGroups": ["authorization.k8s.io"],
            "resources": ["selfsubjectaccessreviews"],
            "verbs": ["create"],
        }
    )
    assert await cluster.session().excess() == []


async def test_missing_metrics_is_null_not_zero() -> None:
    cluster = FakeCluster(None)
    allowed = cluster.session()
    real_list = allowed.api.list

    async def without_metrics(path: str, **params: str) -> Any:
        if "metrics.k8s.io" in path:
            raise KubeError(404, "not found")
        return await real_list(path, **params)

    allowed.api.list = without_metrics
    result = await call(RunDeps(allowed, "shop"), "workload_resources")
    assert result["usage_unavailable"] == "metrics-server is not installed"
    assert result["rows"][0]["cpu"] == {"request": "100m", "usage": None}
    assert result["totals_all_replicas"]["usage"] == {"cpu": None, "memory": None}


def test_quantities() -> None:
    assert parse("250m") == Decimal("0.25")
    assert parse("1e3") == 1000
    assert parse("170440215n") == Decimal("0.170440215")
    assert parse("0.5Gi") == 2**29
    assert parse("12E") == Decimal(12) * 10**18
    assert parse(None) is None
    assert parse("lots") is None
    assert format_cpu(parse("170440215n")) == "170m"
    assert format_cpu(parse("2")) == "2000m"
    assert format_cpu(Decimal(0)) == "0m"
    assert format_memory(parse("701072Ki")) == "684.6Mi"
    assert format_memory(parse("1Gi")) == "1024Mi"


def test_pod_status_matches_what_kubectl_says() -> None:
    pod: dict[str, Any] = {
        "metadata": {
            "name": "web-5d4-x",
            "namespace": "shop",
            "labels": {"pod-template-hash": "5d4"},
            "ownerReferences": [{"kind": "ReplicaSet", "name": "web-5d4", "controller": True}],
        },
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {
                    "name": "main",
                    "ready": False,
                    "restartCount": 7,
                    "state": {"waiting": {"reason": "CrashLoopBackOff", "message": "back-off"}},
                    "lastState": {"terminated": {"exitCode": 137, "reason": "OOMKilled"}},
                }
            ],
        },
    }
    row = views.pod_row(pod)
    assert row["status"] == "CrashLoopBackOff"
    assert row["owner"] == "web"
    assert row["restarts"] == 7
    assert row["reason"] == "main: last exit 137 (OOMKilled)"
    assert views.pod_has_problem(row)


async def test_crash_logs_fall_back_to_the_current_run(monkeypatch: pytest.MonkeyPatch) -> None:
    class Logs:
        async def direct_call_tool(self, _name: str, arguments: dict[str, Any]) -> str:
            gone = "unable to retrieve container logs for containerd://abc"
            return gone if arguments["previous"] else "FATAL: bad config"

    @asynccontextmanager
    async def mcp(_self: ClusterSession) -> AsyncGenerator[Logs]:
        yield Logs()

    monkeypatch.setattr(ClusterSession, "mcp", mcp)
    deps = RunDeps(FakeCluster(None).session(), "shop")
    result = await call(deps, "pod_logs", pod="web-1", previous=True)
    assert (result["run"], result["log"]) == ("current", "FATAL: bad config")


def test_event_repeats_are_not_named_like_a_count_of_restarts() -> None:
    def backoff(uid: str, count: int) -> dict[str, Any]:
        return {
            "metadata": {"name": uid, "namespace": "shop"},
            "involvedObject": {"kind": "Pod", "name": "web-1"},
            "type": "Warning",
            "reason": "BackOff",
            "count": count,
            "lastTimestamp": f"2026-01-01T00:0{count}:00Z",
        }

    (row,) = views.event_rows([backoff("a", 4), backoff("b", 7)])
    assert row["times_reported"] == 11
    assert "count" not in row


async def test_lookups_stop_before_the_limit_that_would_lose_the_answer() -> None:
    deps = RunDeps(FakeCluster(None).session(), None)
    for _ in range(LOOKUP_BUDGET):
        assert "error" not in await call(deps, "workload_health", show="all")
    assert "budget" in (await call(deps, "workload_health", show="all"))["error"]
    assert any("Stopped after" in w for w in deps.warnings)
    assert USAGE_LIMITS.tool_calls_limit is not None
    assert USAGE_LIMITS.tool_calls_limit > LOOKUP_BUDGET + 5  # room to be told, and still answer


async def test_a_made_up_namespace_is_not_reported_as_missing_data() -> None:
    deps = RunDeps(FakeCluster(None).session(), None)
    assert (await call(deps, "pod_logs", pod="n/a", namespace="n/a"))["status"] == 400
    assert deps.warnings == []


async def test_calling_tools_that_do_not_exist_does_not_lose_the_answer() -> None:
    def answer(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        slips = sum(isinstance(m, ModelResponse) for m in messages)
        part = ToolCallPart("none", {}) if slips < 3 else TextPart("root = Card([])")
        return ModelResponse(parts=[part])

    agent = build_agent(FunctionModel(answer), ModelSettings())
    result = await agent.run("hi", deps=RunDeps(FakeCluster(None).session(), None))
    assert result.output == "root = Card([])"


def test_each_problem_is_classified_in_code_not_by_the_model() -> None:
    late = {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}
    stuck = deployment("stuck", "shop", available=2, replicas=2)
    stuck["status"] |= {"updatedReplicas": 1, "conditions": [late]}
    short = deployment("short", "shop", available=0)
    short["status"]["conditions"] = [late]
    updating = deployment("updating", "shop", available=2, replicas=2)
    updating["status"]["updatedReplicas"] = 1
    problems = [
        views.workload_row("Deployment", d).get("problem")
        for d in (stuck, short, updating, deployment("fine", "shop", available=1))
    ]
    assert problems == ["stuck_rollout", "short_of_replicas", None, None]


def test_init_containers_and_missing_limits_follow_the_scheduler() -> None:
    spec: dict[str, Any] = {
        "containers": [
            {"name": "a", "resources": {"requests": {"cpu": "100m"}, "limits": {"cpu": "1"}}},
            {"name": "b", "resources": {}},
        ],
        "initContainers": [{"name": "i", "resources": {"requests": {"cpu": "500m"}}}],
    }
    needs = views.pod_resources(spec)
    assert needs.request["cpu"] == Decimal("0.5")
    assert needs.limit["cpu"] is None
    assert needs.without_request["cpu"] == ["b"]


def test_credentials_are_redacted() -> None:
    for line in (
        "DB_PASSWORD=hunter2 ok",
        'config {"apiKey": "hunter2"}',
        "--auth-token hunter2",
        "postgres://app:hunter2@db:5432/x",
        "Authorization: Bearer hunter2hunter2",
    ):
        assert "hunter2" not in text(line), line
    env = {"env": [{"name": "API_TOKEN", "value": "hunter2"}, {"name": "PORT", "value": "80"}]}
    cleaned = json.dumps(document(env))
    assert "hunter2" not in cleaned
    assert '"80"' in cleaned
    assert text("GET /healthz 200") == "GET /healthz 200"


def test_created_identity_is_read_only_and_gets_secrets_only_on_request() -> None:
    for item in manifests(["shop"]):
        for rule in item.get("rules", []):
            assert set(rule["verbs"]) == set(READ)
            assert not {"*", "secrets"} & set(rule["resources"])
            assert "*" not in rule["apiGroups"]
    kinds = [m["kind"] for m in manifests(["shop", "data"])]
    assert kinds.count("RoleBinding") == 2
    assert kinds.count("ClusterRoleBinding") == 1  # only nodes, namespaces and the like
    assert [m["kind"] for m in manifests([])].count("ClusterRoleBinding") == 2
    assert '"secrets"' in manifests_text(["shop"], secrets=True)
    assert '"secrets"' not in manifests_text(["shop"])

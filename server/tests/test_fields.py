"""Field selection: exact values, honest gaps, and nothing forbidden in any answer."""

import json
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from kubescryer.agent import INSTRUCTIONS
from kubescryer.cluster.schema import PathError, parse_path, render
from kubescryer.field_tools import build_field_toolset
from kubescryer.tools import RunDeps, build_toolset
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ModelRetry, ToolRetryError
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import AbstractToolset
from pydantic_ai.usage import RunUsage

from tests.field_cluster import NUMBER, TEXT, FieldCluster, obj, pod

SNAPSHOT = Path(__file__).parent / "snapshots" / "model_contract_off.json"


def context(deps: RunDeps) -> RunContext[RunDeps]:
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage())


async def call(deps: RunDeps, tool: str, **arguments: Any) -> dict[str, Any]:
    ctx = context(deps)
    toolset = build_field_toolset()
    known = (await toolset.get_tools(ctx))[tool]
    checked = known.args_validator.validate_python(arguments)
    return await toolset.call_tool(tool, checked, ctx, known)


@pytest.fixture
def cluster() -> FieldCluster:
    return FieldCluster()


@pytest.fixture
def deps(cluster: FieldCluster) -> RunDeps:
    return RunDeps(cluster.session(), None)


# Paths -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "spec.replicas",
        "spec.containers[].image",
        'metadata.labels["app.kubernetes.io/name"]',
        'a[]["k"].b',
    ],
)
def test_paths_round_trip(path: str) -> None:
    assert render(parse_path(path)) == path


@pytest.mark.parametrize(
    "path",
    [
        "",
        ".",
        "..",
        "*",
        "spec.*",
        "spec..image",
        ".spec",
        "spec.",
        "[]",
        '["spec"]',
        "a[0]",
        "a[?(@.x)]",
        "a[]b",
        "__import__('os')",
        'a["x',
        "spec/../data",
        "spec\n.x",
        "a" * 400,
        ".".join("a" * 17),
    ],
)
def test_anything_beyond_plain_paths_is_refused(path: str) -> None:
    with pytest.raises(PathError):
        parse_path(path)


# Values ----------------------------------------------------------------------------------


async def test_values_stay_with_their_container(deps: RunDeps) -> None:
    fields = [
        "spec.containers[].name",
        "spec.containers[].resources.requests.cpu",
        "status.containerStatuses.restartCount",  # the missing [] is filled in
    ]
    result = await call(deps, "list_resources", kind="Pod", fields=fields)
    (item,) = result["items"]
    assert item["spec"]["containers"] == [
        {"name": "main", "resources": {"requests": {"cpu": "250m"}}},
        {"name": "bare", "resources": {}},
        {"name": "late", "resources": {"requests": {"cpu": "1"}}},
    ]
    assert item["status"]["containerStatuses"] == [{"restartCount": 0}]
    assert item["metadata"] == {"name": "web-1", "namespace": "shop"}
    assert result["requested_fields"] == [
        "spec.containers[].name",
        'spec.containers[].resources.requests["cpu"]',
        "status.containerStatuses[].restartCount",
    ]


async def test_null_zero_false_empty_and_missing_stay_different(deps: RunDeps) -> None:
    fields = ["spec.size", "spec.enabled", "spec.note", "spec.tags", "status.state"]
    result = await call(deps, "list_resources", kind="Widget", fields=fields)
    assert result["items"][0]["spec"] == {"size": 0, "enabled": False, "note": None, "tags": []}
    broken = await call(
        deps,
        "list_resources",
        kind="Deployment",
        namespace="chaos",
        fields=["status.availableReplicas"],
    )
    assert broken["items"][0]["status"] == {"availableReplicas": 0}


async def test_a_missing_valid_field_is_not_an_error_but_a_wrong_one_is(
    cluster: FieldCluster, deps: RunDeps
) -> None:
    del cluster.objects["deployments"][0]["status"]["availableReplicas"]
    field = "status.availableReplicas"
    result = await call(deps, "list_resources", kind="Deployment", namespace="shop", fields=[field])
    assert result["items"][0]["status"] == {}
    assert result["requested_fields"] == [field]
    wrong = await call(
        deps, "list_resources", kind="Deployment", fields=["status.avilableReplicas"]
    )
    assert wrong["status"] == 400
    assert "did you mean availableReplicas" in wrong["error"]
    assert deps.warnings == []


async def test_label_keys_with_dots_and_slashes(deps: RunDeps) -> None:
    field = 'metadata.labels["app.kubernetes.io/name"]'
    result = await call(deps, "list_resources", kind="Pod", fields=[field])
    assert result["items"][0]["metadata"]["labels"] == {"app.kubernetes.io/name": "web"}


async def test_one_object(deps: RunDeps) -> None:
    ask = {"kind": "Pod", "namespace": "shop", "fields": ["spec.nodeName"]}
    result = await call(deps, "get_resource", name="web-1", **ask)
    assert result["item"]["spec"] == {"nodeName": "n1"}
    assert (await call(deps, "get_resource", name="nope", **ask))["status"] == 404


async def test_cluster_scoped_kinds(cluster: FieldCluster, deps: RunDeps) -> None:
    result = await call(deps, "list_resources", kind="Node", fields=["status.phase"])
    assert result["items"] == [{"metadata": {"name": "n1"}, "status": {"phase": "Up"}}]
    cluster.readable = {"shop"}
    scoped = RunDeps(cluster.session(), None)
    refused = await call(scoped, "list_resources", kind="Node", fields=["status.phase"])
    assert refused["status"] == 403


# What may be seen --------------------------------------------------------------------------

KINDS = ["Pod", "Widget", "ConfigMap", "Deployment", "Node", "Secret"]
PARENTS = ["metadata", "spec", "status", "data", "stringData", "type"]


async def test_choosing_a_parent_never_brings_a_secret_value(
    cluster: FieldCluster, deps: RunDeps
) -> None:
    cluster.reads_secrets = True
    for kind, parent in product(KINDS, PARENTS):
        deps.lookups = 0
        result = await call(deps, "list_resources", kind=kind, fields=[parent])
        described = await call(deps, "describe_resource_fields", kind=kind, path=parent, depth=3)
        assert "CANARY" not in json.dumps([result, described, deps.warnings]), (kind, parent)


async def test_of_a_secret_only_name_type_and_keys_are_shown(
    cluster: FieldCluster, deps: RunDeps
) -> None:
    cluster.reads_secrets = True
    fields = ["metadata", "type", "data", 'data["pw"]', "stringData", "metadata.annotations"]
    ask = {"kind": "Secret", "fields": fields}
    listed = await call(deps, "list_resources", **ask)
    one = await call(deps, "get_resource", name="db", namespace="shop", **ask)
    for result, item in [(listed, listed["items"][0]), (one, one["item"])]:
        assert "CANARY" not in json.dumps(result)
        assert "never shows Secret values" in result["note"]
        assert (item["metadata"]["name"], item["type"]) == ("db", "Opaque")
        assert item["data"] == {"pw": "[redacted]", "user": "[redacted]"}
        assert "annotations" not in item["metadata"]


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("Pod", "metadata.annotations", "OPEN-annotation"),
        ("Pod", 'metadata.annotations["note"]', "OPEN-annotation"),
        ("Pod", "spec.containers[].env[].value", "OPEN-env"),
        ("Pod", "spec.containers[].livenessProbe.httpGet.httpHeaders[].value", "OPEN-header"),
        ("Pod", "status.containerStatuses[].lastState.terminated.message", "OPEN-crash-output"),
        ("ConfigMap", "data", "OPEN-configmap"),
        ("ConfigMap", 'data["motd"]', "OPEN-configmap"),
        ("Widget", "spec.config", "OPEN-unknown"),
        ("Widget", "spec.config.deep", "OPEN-unknown"),
        ("Widget", "spec.options", "OPEN-map-value"),
        ("Widget", "spec.apiKey", "OPEN-api-key"),
        ("Widget", "spec.loop", "OPEN-loop"),
        ("Widget", "spec.remote.x", "OPEN-remote"),
        ("Widget", 'spec.half["OPEN-undeclared"]', "OPEN-undeclared"),
    ],
)
async def test_everything_else_the_identity_can_read_is_shown(
    deps: RunDeps, kind: str, field: str, value: str
) -> None:
    result = await call(deps, "list_resources", kind=kind, fields=[field])
    assert value in json.dumps(result["items"])
    assert "not_shown" not in result


async def test_credentials_are_redacted_as_in_the_rest_of_the_app(
    cluster: FieldCluster, deps: RunDeps
) -> None:
    container = cluster.objects["pods"][0]["spec"]["containers"][0]
    container["env"].append({"name": "DB_PASSWORD", "value": "CANARY-env"})
    cluster.objects["configmaps"][0]["data"]["api-key"] = "CANARY-config"
    for field in ("spec", "spec.containers[].env[].value", "spec.containers[].args"):
        pods = await call(deps, "list_resources", kind="Pod", fields=[field])
        assert "[redacted]" in json.dumps(pods)
        assert "CANARY" not in json.dumps(pods)
    for field in ("data", 'data["api-key"]'):
        config = await call(deps, "list_resources", kind="ConfigMap", fields=[field])
        assert config["items"][0]["data"]["api-key"] == "[redacted]"


async def test_a_path_the_schema_cannot_confirm_is_followed_and_marked(deps: RunDeps) -> None:
    ask = {"kind": "Widget", "fields": ["spec.config.deep", "spec.config.typo", "spec.half.known"]}
    result = await call(deps, "list_resources", **ask)
    assert result["items"][0]["spec"]["config"] == {"deep": {"OPEN-unknown-key": "OPEN-unknown"}}
    assert result["not_in_schema"]["fields"] == ["spec.config.deep", "spec.config.typo"]
    through = await call(deps, "list_resources", kind="Widget", fields=["spec.config.deep[].x"])
    assert "spec.config.deep" in through["not_shown"]
    assert through["items"][0]["spec"]["config"]["deep"] == "[not shown: see not_shown]"


@pytest.mark.parametrize("field", ["metadata.managedFields", "metadata.managedFields[].manager"])
async def test_bookkeeping_is_left_out_and_said_so(deps: RunDeps, field: str) -> None:
    alone = await call(deps, "list_resources", kind="Pod", fields=[field])
    assert alone["status"] == 400
    mixed = await call(deps, "list_resources", kind="Pod", fields=[field, "metadata.labels"])
    assert mixed["not_shown"] == {field: "bookkeeping of the API server"}


async def test_secrets_the_identity_cannot_read_are_named_as_a_gap(deps: RunDeps) -> None:
    result = await call(deps, "list_resources", kind="Secret", fields=["type"])
    assert result["complete"] is False
    assert result["items"] == []


async def test_there_is_no_way_to_ask_for_a_whole_object(deps: RunDeps) -> None:
    for tool, arguments in [
        ("list_resources", {"kind": "Pod"}),
        ("get_resource", {"kind": "Pod", "name": "web-1", "namespace": "shop"}),
    ]:
        with pytest.raises((ModelRetry, ToolRetryError, ValueError)):
            await call(deps, tool, **arguments)


# Schemas -----------------------------------------------------------------------------------


async def test_a_field_added_to_a_custom_resource_is_found(
    cluster: FieldCluster, deps: RunDeps
) -> None:
    ask = {"kind": "Widget", "fields": ["status.drill.grade"]}
    assert (await call(deps, "list_resources", **ask))["status"] == 400
    status = cluster.documents["apis/lab.example.test/v1"]["Widget"]["properties"]["status"]
    status["properties"]["drill"] = obj(grade=TEXT, percent=NUMBER)
    cluster.objects["widgets"][0]["status"]["drill"] = {"grade": "B"}
    described = await call(deps, "describe_resource_fields", kind="Widget", path="status", depth=2)
    assert {"path": "status.drill.grade", "type": "string"} in described["fields"]
    result = await call(deps, "list_resources", **ask)
    assert result["items"][0]["status"] == {"drill": {"grade": "B"}}


async def test_documents_are_read_once_until_they_change(
    cluster: FieldCluster, deps: RunDeps
) -> None:
    for _ in range(3):
        await call(deps, "describe_resource_fields", kind="Pod")
        await call(deps, "list_resources", kind="Pod", fields=["spec.nodeName"])
    assert cluster.schema_reads == ["api/v1"]
    other = RunDeps(cluster.session(), None)  # another connection shares nothing
    await call(other, "describe_resource_fields", kind="Pod")
    assert cluster.schema_reads == ["api/v1"] * 2


async def test_a_kind_in_two_groups_is_never_guessed(cluster: FieldCluster, deps: RunDeps) -> None:
    assert (await call(deps, "describe_resource_fields", kind="Gateway"))["status"] == 404
    cluster.gateways = True  # installed after the first look
    both = await call(deps, "describe_resource_fields", kind="Gateway")
    assert both["status"] == 400
    assert "net.example.test/v1 or mesh.example.test/v1" in both["error"]
    one = await call(
        deps, "describe_resource_fields", kind="Gateway", api_version="net.example.test/v1"
    )
    assert one["resource_type"]["apiVersion"] == "net.example.test/v1"


async def test_without_a_schema_nothing_is_sent(cluster: FieldCluster, deps: RunDeps) -> None:
    cluster.gateways = True
    missing = await call(
        deps,
        "list_resources",
        kind="Gateway",
        api_version="mesh.example.test/v1",
        fields=["spec.address"],
    )
    assert "publishes no schema" in missing["error"]
    cluster.schemas_forbidden = True
    ask = {"kind": "Pod", "fields": ["spec.nodeName"]}
    refused = await call(RunDeps(cluster.session(), None), "list_resources", **ask)
    assert refused["status"] == 403
    assert "cannot be read" in refused["error"]
    assert not cluster.lists


# Gaps --------------------------------------------------------------------------------------


async def test_gaps_in_access_are_named(cluster: FieldCluster) -> None:
    cluster.readable = {"shop"}
    deps = RunDeps(cluster.session(), None)
    result = await call(deps, "list_resources", kind="Deployment", fields=["spec.replicas"])
    assert result["complete"] is False
    assert result["coverage"]["unreadable_namespaces"] == ["chaos", "restricted"]
    assert any("chaos" in w for w in deps.warnings)
    outside = RunDeps(cluster.session(), "shop")
    ask = {"kind": "Pod", "namespace": "chaos", "fields": ["spec.nodeName"]}
    assert (await call(outside, "list_resources", **ask))["status"] == 403


async def test_cut_results_are_never_called_complete(cluster: FieldCluster, deps: RunDeps) -> None:
    cluster.objects["pods"] = [pod(f"web-{i}") for i in range(200)]
    result = await call(deps, "list_resources", kind="Pod", fields=["spec.nodeName"])
    counts = (result["complete"], result["total"], result["returned"], result["items_omitted"])
    assert counts == (False, 200, 150, 50)
    assert "Showing 150 of 200 pods" in deps.warnings

    long = pod("long")
    long["spec"]["containers"] *= 40
    long["spec"]["containers"][0]["image"] = "x" * 5000
    cluster.objects["pods"] = [long] * 20
    wide = await call(deps, "list_resources", kind="Pod", fields=["spec.containers[].image"])
    assert wide["complete"] is False
    assert "spec.containers: first 50 elements of each" in wide["shortened"]
    assert len(json.dumps(wide)) < 60_000

    many = [f'metadata.labels["k{i}"]' for i in range(30)]
    assert (await call(deps, "list_resources", kind="Pod", fields=many))["status"] == 400


# The flag ----------------------------------------------------------------------------------


async def contract(toolset: AbstractToolset[RunDeps], deps: RunDeps) -> list[dict[str, Any]]:
    tools = await toolset.get_tools(context(deps))
    return [
        {
            "name": name,
            "description": tool.tool_def.description,
            "parameters": tool.tool_def.parameters_json_schema,
        }
        for name, tool in tools.items()
    ]


async def test_flag_off_the_model_sees_exactly_what_it_saw_before(deps: RunDeps) -> None:
    """When a tool changes on purpose, write `contract(build_toolset(), ...)` to the snapshot."""
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    seen = {"instructions": INSTRUCTIONS, "tools": await contract(build_toolset(), deps)}
    assert seen == expected


async def test_flag_on_replaces_the_tools_for_whole_objects(deps: RunDeps) -> None:
    off = {t["name"]: t for t in await contract(build_toolset(), deps)}
    on = {t["name"]: t for t in await contract(build_field_toolset(), deps)}
    assert on.keys() - off.keys() == {"discover_resource_types", "describe_resource_fields"}
    assert off.keys() <= on.keys()
    changed = {name for name in off if off[name] != on[name]}
    assert changed == {"list_resources", "get_resource"}
    for name in changed:
        assert "fields" in on[name]["parameters"]["required"]

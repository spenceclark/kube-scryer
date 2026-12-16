"""What the user does not share stays on this machine, on every path to the model.

Like test_outbound, this looks at the requests that really go to the model provider.
"""

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from kubescryer.api import create_app
from kubescryer.cluster.session import ClusterSession
from kubescryer.config import Settings
from kubescryer.sharing import WITHHELD, Sharing
from kubescryer.storage import Store

from tests.conftest import sse_events
from tests.field_cluster import FieldCluster
from tests.test_api import SCOPE, ask_body, new_thread
from tests.test_outbound import Provider, browser, database_bytes

CANARIES = {
    "configmaps": ["CANARY-config-value", "canary-cfg"],
    "secret_names": ["canary-sec"],
    "pod_logs": ["CANARY-log-line", "CANARY-last-words"],
}
POD: dict[str, Any] = {
    "metadata": {"name": "web-1", "namespace": "shop"},
    "spec": {
        "imagePullSecrets": [{"name": "canary-sec-pull"}],
        "volumes": [
            {"name": "tls", "secret": {"secretName": "canary-sec-tls"}},
            {"name": "conf", "configMap": {"name": "canary-cfg"}},
            {"name": "all", "projected": {"sources": [{"secret": {"name": "canary-sec-p"}}]}},
        ],
        "containers": [
            {
                "name": "main",
                "image": "web:1.2",
                "envFrom": [
                    {"secretRef": {"name": "canary-sec-env"}},
                    {"configMapRef": {"name": "canary-cfg-env"}},
                ],
                "env": [
                    {
                        "name": "X",
                        "valueFrom": {"secretKeyRef": {"name": "canary-sec-key", "key": "k"}},
                    }
                ],
            }
        ],
    },
    "status": {
        "phase": "Pending",
        "containerStatuses": [
            {
                "name": "main",
                "ready": False,
                "state": {
                    "waiting": {"reason": "Error", "message": 'secret "canary-sec" not found'}
                },
                "lastState": {},
            },
            {
                "name": "side",
                "lastState": {"terminated": {"exitCode": 1, "message": "CANARY-last-words"}},
            },
        ],
    },
}
EVENTS: list[dict[str, Any]] = [
    {
        "metadata": {"name": f"e{i}", "namespace": "shop"},
        "involvedObject": {"kind": kind, "name": name},
        "type": "Warning",
        "reason": f"R{i}",
        "message": message,
        "lastTimestamp": "2099-01-01T00:00:00Z",
    }
    for i, (kind, name, message) in enumerate(
        [
            ("Pod", "web-1", 'configmap "canary-cfg" not found'),
            ("Pod", "web-1", "couldn't find key a in Secret shop/canary-sec"),
            ("Secret", "canary-sec", "rotated"),
            ("ConfigMap", "canary-cfg", "changed"),
        ]
    )
]
CALLS: list[tuple[str, dict[str, Any]]] = [
    ("list_resources", {"kind": "ConfigMap"}),
    ("get_resource", {"kind": "configmaps", "name": "canary-cfg-x", "namespace": "shop"}),
    ("list_resources", {"kind": "Secret"}),
    ("get_resource", {"kind": "Secret", "name": "db", "namespace": "shop"}),
    ("get_resource", {"kind": "Pod", "name": "web-1"}),
    ("list_pods", {}),
    ("recent_events", {}),
    ("pod_logs", {"pod": "web-1"}),
]
FIELDS = {"ConfigMap": ["data", "metadata"], "configmaps": ["data"], "Secret": ["data"]}


class Cluster(FieldCluster):
    def __init__(self) -> None:
        super().__init__()
        self.reads_secrets = True
        self.asked_mcp: list[str] = []
        config = {"name": "canary-cfg-x", "namespace": "shop"}
        self.objects["configmaps"] = [{"metadata": config, "data": {"a": "CANARY-config-value"}}]
        self.objects["secrets"][0]["metadata"]["name"] = "canary-sec-own"
        self.objects["pods"] = [deepcopy(POD)]
        self.objects["events"] = EVENTS

    async def direct_call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.asked_mcp.append(f"{name} {arguments.get('kind', '')}".strip())
        if name == "pods_log":
            return "CANARY-log-line"
        items = self.objects["configmaps" if arguments["kind"] == "ConfigMap" else "pods"]
        if name == "resources_get":
            return {"kind": arguments["kind"], **items[0]}
        return {"items": [{"Name": i["metadata"]["name"]} for i in items]}


@pytest.fixture
def cluster(monkeypatch: pytest.MonkeyPatch) -> Cluster:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    double = Cluster()

    @asynccontextmanager
    async def mcp(_self: ClusterSession) -> AsyncGenerator[Cluster]:
        yield double

    monkeypatch.setattr(ClusterSession, "mcp", mcp)
    return double


async def ask(client: httpx.AsyncClient, tid: str, question: str = "u1") -> httpx.Response:
    body = ask_body(tid, (question, "user", "Show all"))
    return await client.post("/api/chat", json=body, headers=SCOPE)


async def switch(client: httpx.AsyncClient, name: str, on: bool) -> None:
    assert (await client.put(f"/api/settings/{name}", json={"on": on})).status_code == 204


def calls(field_selection: bool) -> list[tuple[str, dict[str, Any]]]:
    if not field_selection:
        return CALLS
    generic = {"list_resources", "get_resource"}
    return [
        (n, a | {"fields": FIELDS.get(a["kind"], ["spec", "status"])} if n in generic else a)
        for n, a in CALLS
    ]


@pytest.mark.parametrize("field_selection", [False, True])
@pytest.mark.parametrize("off", [[], ["configmaps"], ["secret_names"], ["pod_logs"], [*CANARIES]])
async def test_nothing_that_is_off_is_sent_stored_logged_or_shown(  # noqa: PLR0913, PLR0917
    settings: Settings,
    tmp_path: Path,
    cluster: Cluster,
    capfd: pytest.CaptureFixture[str],
    off: list[str],
    field_selection: bool,
) -> None:
    provider = Provider(calls(field_selection))
    app = create_app(settings, provider.model(), connect=cluster.session)
    shown = ""
    async for client in browser(app):
        await switch(client, "field_selection", field_selection)
        for name in off:
            await switch(client, name, False)
        tid = await new_thread(client)
        reply = await ask(client, tid)
        assert sse_events(reply.text)[-1]["type"] == "RUN_FINISHED"
        shown = reply.text
        run = (await client.get("/api/meta")).json()["threads"][tid]["runs"][0]
        assert len([w for w in run["warnings"] if "off in Settings" in w]) == len(off)
    assert len(provider.sent) == len(CALLS) + 1
    logged = capfd.readouterr().err
    assert "not_shared" in logged
    # The name the model itself asked for is the only one that may come back.
    sent = provider.sent[-1].replace('"name":"canary-cfg-x"', "").replace('\\"canary-cfg-x\\"', "")
    for name, canaries in CANARIES.items():
        for canary in canaries:
            assert (canary in sent) == (name not in off), canary
            if name in off and canary != "canary-cfg":
                assert canary not in shown
                assert canary.encode() not in database_bytes(tmp_path)
                assert canary not in logged
    assert "web:1.2" in sent
    assert ("not_shared_by_user" in sent) == bool(off)
    if "pod_logs" in off:
        assert "pods_log" not in cluster.asked_mcp
    if "configmaps" in off:
        assert not any("ConfigMap" in asked for asked in cluster.asked_mcp)
        assert not any("configmaps" in path for path in cluster.lists)
    if "secret_names" in off:
        assert not any("secrets" in path for path in cluster.lists)


def app_with(settings: Settings, cluster: Cluster, provider: Provider) -> FastAPI:
    return create_app(settings, provider.model(), connect=cluster.session)


async def test_a_chat_that_may_hold_withheld_data_is_not_sent_again(
    settings: Settings, cluster: Cluster
) -> None:
    provider = Provider([("pod_logs", {"pod": "web-1"})])
    async for client in browser(app_with(settings, cluster, provider)):
        tid = await new_thread(client)
        assert (await ask(client, tid)).status_code == 200
        sent = len(provider.sent)
        await switch(client, "pod_logs", False)
        refused = await ask(client, tid, "u2")
        assert refused.status_code == 409
        assert "pod logs, which you no longer share" in refused.json()["detail"]
        assert len(provider.sent) == sent
        assert len((await client.get(f"/api/threads/get/{tid}")).json()) > 1  # still readable

        fresh = await new_thread(client)
        assert (await ask(client, fresh)).status_code == 200
        assert (await ask(client, fresh, "u2")).status_code == 200
        await switch(client, "pod_logs", True)  # now it may be read, so from here on it may be held
        assert (await ask(client, fresh, "u3")).status_code == 200
        assert (await ask(client, tid, "u3")).status_code == 200
        await switch(client, "pod_logs", False)
        assert (await ask(client, fresh, "u4")).status_code == 409


async def test_settings_are_saved_and_checked(settings: Settings, cluster: Cluster) -> None:
    everything = {"configmaps": True, "secret_names": True, "pod_logs": True}
    experiments = {"field_selection": False, "inspector": False}
    async for client in browser(app_with(settings, cluster, Provider([]))):
        meta = (await client.get("/api/meta")).json()
        assert meta["settings"] == {**everything, **experiments}
        await switch(client, "secret_names", False)
        assert (await client.put("/api/settings/other", json={"on": False})).status_code == 422
        assert (await client.put("/api/settings/pod_logs", json={"on": "no"})).status_code == 422
    async for client in browser(app_with(settings, cluster, Provider([]))):  # after a restart
        meta = (await client.get("/api/meta")).json()
        assert meta["settings"] == {**everything, "secret_names": False, **experiments}


def test_chats_from_before_the_settings_count_as_holding_anything(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    store = Store(path)
    tid = store.create_thread("t", "demo", "All").id
    store._execute("ALTER TABLE threads DROP COLUMN shared")  # pyright: ignore[reportPrivateUsage]
    thread = Store(path).get_thread(tid)
    assert thread is not None
    assert set(thread.shared) == {"configmaps", "secret_names", "pod_logs"}


@pytest.mark.parametrize(
    "message",
    [
        'MountVolume.SetUp failed for volume "tls" : secret "NAME" not found',
        'MountVolume.SetUp failed for volume "v" : object "shop"/"NAME" not registered',
        "couldn't find key pw in Secret shop/NAME",
        'secrets "NAME" is forbidden',
        "secret NAME not found",
        'Stored new private key in temporary Secret resource "NAME"',
        "Unable to retrieve some image pull secrets (NAME, NAME); attempting",
        "GET /api/v1/namespaces/shop/secrets/NAME",
        'secret "NAME',  # cut off
    ],
)
def test_secret_names_in_messages(message: str) -> None:
    hidden = Sharing(secret_names=False).withhold(message.replace("NAME", "web-tls"))
    assert "web-tls" not in hidden
    assert WITHHELD in hidden
    assert Sharing(configmaps=False).withhold('secret "web-tls" not found').count("web-tls") == 1


@pytest.mark.parametrize(
    "value",
    [
        'pod "my-secret" not found, "x"',
        "the secret was not found",
        "secret does not exist",
        "/var/run/secrets/kubernetes.io/serviceaccount",
        "configmaps: 2/10",
        {"hard": {"secrets": "10", "count/configmaps": "5"}},
        {"kind": "Deployment", "name": "web"},
        {"rules": [{"resources": ["pods"], "resourceNames": ["web"]}]},
        {"terminated": {"exitCode": 1, "reason": "Error"}},
        {"resources": {"requests": {"cpu": "1"}}},
        {"tolerations": [{"key": "pool", "operator": "Exists"}], "env": [{"name": "A"}]},
        "[main] starting",
    ],
)
def test_what_names_nothing_is_kept(value: Any) -> None:
    assert Sharing(secret_names=False, configmaps=False, pod_logs=False).withhold(value) == value


def test_references_in_other_kinds() -> None:
    value: dict[str, Any] = {
        "rules": [{"resources": ["secrets"], "resourceNames": ["web-tls"]}],
        "tls": [{"hosts": ["shop.test"], "secretName": "web-tls"}],
        "certificateRefs": [{"name": "web-tls"}],
        "ref": {"kind": "Secret", "name": "web-tls"},
        "Secret": "web-tls",
        "credentials": {"name": "web-tls", "key": "token"},
        "volumes": [{"name": "web-tls", "secret": {"secretName": "web-tls"}}],
        "volumeMounts": [{"name": "web-tls", "mountPath": "/etc/web-tls"}],
        "annotations": {"applied": '{"spec":{"volumes":[{"secret":{"secretName":"web-tls"}}]}}'},
    }
    hidden = json.dumps(Sharing(secret_names=False).withhold(value))
    assert "web-tls" not in hidden
    assert "shop.test" in hidden
    workload = {"name": "web-tls", "ref": {"kind": "Secret", "name": "web-tls"}}
    assert Sharing(secret_names=False).withhold(workload)["name"] == "web-tls"
    assert "web-tls" not in Sharing(configmaps=False).withhold("--nginx-configmap=shop/web-tls")

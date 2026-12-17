"""Signing in with what is in a kubeconfig: a token, a certificate, or a plugin."""

import asyncio
import json
import ssl
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from kubescryer.cluster.client import KubeApi, KubeError
from kubescryer.cluster.registry import (
    Cluster,
    ClusterError,
    ClusterRegistry,
    kubeconfig_text,
    read_context,
)
from kubescryer.cluster.session import ClusterSession

V1 = "client.authentication.k8s.io/v1"
# Counts its runs in a file, so every token it gives is a different one.
PLUGIN = """
import json, os, pathlib, sys
runs = pathlib.Path(sys.argv[1])
number = len(runs.read_text()) + 1 if runs.exists() else 1
runs.write_text("x" * number)
if os.environ.get("FAIL"):
    sys.exit("The SSO session has expired")
asked = json.loads(os.environ["KUBERNETES_EXEC_INFO"])
runs.with_suffix(".asked").write_text(json.dumps(asked))
status = {"token": f"token-{number}"}
if expires := os.environ.get("EXPIRES"):
    status["expirationTimestamp"] = expires
print(json.dumps({"apiVersion": asked["apiVersion"], "kind": "ExecCredential", "status": status}))
"""


class Plugin:
    """A kubeconfig that signs in with the plugin above."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.runs = folder / "runs.txt"
        script = folder / "plugin.py"
        script.write_text(PLUGIN, encoding="utf-8")
        self.user: dict[str, Any] = {
            "apiVersion": V1,
            "command": sys.executable,
            "args": [str(script), str(self.runs)],
            "env": None,
            "interactiveMode": "IfAvailable",
        }

    def cluster(self, *, body: dict[str, Any] | None = None, **user: Any) -> Cluster:
        path = self.folder / "config"
        path.write_text(kubeconfig({"exec": self.user | user}, body), encoding="utf-8")
        return read_context(path)

    @property
    def count(self) -> int:
        return len(self.runs.read_text(encoding="utf-8")) if self.runs.exists() else 0


@pytest.fixture
def plugin(tmp_path: Path) -> Plugin:
    return Plugin(tmp_path)


def kubeconfig(user: dict[str, Any], cluster: dict[str, Any] | None = None) -> str:
    return json.dumps(  # JSON is valid YAML
        {
            "clusters": [
                {"name": "c", "cluster": {"server": "https://k8s.test"} | (cluster or {})}
            ],
            "users": [{"name": "u", "user": user}],
            "contexts": [{"name": "demo", "context": {"cluster": "c", "user": "u"}}],
        }
    )


class Api:
    """An API server that answers with the token it was sent, and refuses the ones it is told to."""

    def __init__(self, *refused: str) -> None:
        self.refused = {f"Bearer {token}" for token in refused}
        self.seen: list[str | None] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sent = request.headers.get("authorization")
        self.seen.append(sent)
        return httpx.Response(401 if sent in self.refused else 200, json={"message": "no"})

    def connect(self, cluster: Cluster) -> KubeApi:
        return KubeApi(cluster, transport=httpx.MockTransport(self))


def in_minutes(minutes: int) -> list[dict[str, str]]:
    at = datetime.now(UTC) + timedelta(minutes=minutes)
    return [{"name": "EXPIRES", "value": at.isoformat()}]


async def test_a_plugin_signs_in_once_for_parallel_requests(plugin: Plugin) -> None:
    server = Api()
    api = server.connect(plugin.cluster(env=in_minutes(10)))
    await asyncio.gather(*(api.get("/api") for _ in range(5)))
    assert server.seen == ["Bearer token-1"] * 5
    assert plugin.count == 1
    assert api.token == "token-1"


async def test_an_expired_credential_is_renewed(plugin: Plugin) -> None:
    server = Api()
    api = server.connect(plugin.cluster(env=in_minutes(-1)))
    await api.get("/api")
    await api.get("/api")
    assert server.seen == ["Bearer token-1", "Bearer token-2"]


async def test_a_refused_credential_is_renewed_once(plugin: Plugin) -> None:
    server = Api("token-1")
    await server.connect(plugin.cluster()).get("/api")
    assert server.seen == ["Bearer token-1", "Bearer token-2"]

    stubborn = Api("token-3", "token-4", "token-5")
    with pytest.raises(KubeError) as failure:
        await stubborn.connect(plugin.cluster()).get("/api")
    assert failure.value.status == 401
    assert len(stubborn.seen) == 2


async def test_a_refused_token_of_our_own_is_not_tried_again(plugin: Plugin) -> None:
    server = Api("fixed")
    cluster = plugin.cluster().model_copy(update={"plugin": None, "token": "fixed"})
    with pytest.raises(KubeError):
        await server.connect(cluster).get("/api")
    assert server.seen == ["Bearer fixed"]
    assert plugin.count == 0


async def test_what_a_failing_plugin_says_is_kept_from_the_model(plugin: Plugin) -> None:
    api = Api().connect(plugin.cluster(env=[{"name": "FAIL", "value": "1"}]))
    with pytest.raises(KubeError, match="sign in again") as failure:
        await api.get("/api")
    assert "SSO" in failure.value.detail
    assert "SSO" not in str(failure.value)


async def test_a_missing_plugin_is_named(plugin: Plugin) -> None:
    api = Api().connect(plugin.cluster(command="no-such-plugin", installHint="Get it at x"))
    with pytest.raises(KubeError, match=r"'no-such-plugin' .* not installed") as failure:
        await api.get("/api")
    assert failure.value.detail == "Get it at x"


async def test_an_unusable_answer_is_not_quoted(plugin: Plugin) -> None:
    api = Api().connect(plugin.cluster(args=["-c", 'print(\'{"status": "hunter2"}\')']))
    with pytest.raises(KubeError, match="cannot be used") as failure:
        await api.get("/api")
    assert "hunter2" not in f"{failure.value}{failure.value.detail}"


async def test_a_plugin_is_told_about_the_cluster_only_if_it_asks(plugin: Plugin) -> None:
    asked = plugin.runs.with_suffix(".asked")
    extension = {"name": "client.authentication.k8s.io/exec", "extension": {"audience": "x"}}
    body = {"extensions": [extension]}
    await Api().connect(plugin.cluster(body=body)).get("/api")
    assert json.loads(asked.read_text(encoding="utf-8"))["spec"] == {"interactive": False}

    cluster = plugin.cluster(body=body, provideClusterInfo=True)
    registered = ClusterRegistry(plugin.folder / "clusters").add(cluster)
    await Api().connect(read_context(registered.path)).get("/api")
    assert json.loads(asked.read_text(encoding="utf-8"))["spec"]["cluster"] == {
        "server": "https://k8s.test",
        "config": {"audience": "x"},
    }


def test_a_plugin_survives_registration(plugin: Plugin) -> None:
    cluster = plugin.cluster(env=[{"name": "AWS_PROFILE", "value": "dev"}])
    added = ClusterRegistry(plugin.folder / "clusters").add(cluster)
    assert read_context(added.path).plugin == cluster.plugin
    assert read_context(added.path) == added  # otherwise every request opens a new session


def test_a_plugin_next_to_the_kubeconfig_is_found_after_registration(plugin: Plugin) -> None:
    found = plugin.cluster(command="./bin/login").plugin
    assert found
    assert Path(found.command) == (plugin.folder / "bin/login").resolve()


@pytest.mark.parametrize(
    "user",
    [{"apiVersion": "client.authentication.k8s.io/v1alpha1"}, {"interactiveMode": "Always"}],
)
def test_plugins_that_cannot_work_are_refused_at_once(plugin: Plugin, user: dict[str, Any]) -> None:
    with pytest.raises(ClusterError):
        plugin.cluster(**user)


def test_a_user_without_any_credentials_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "config"
    path.write_text(kubeconfig({"tokenFile": "x"}), encoding="utf-8")
    with pytest.raises(ClusterError, match="does not support"):
        read_context(path)


async def test_the_mcp_server_gets_the_token_and_not_the_plugin(plugin: Plugin) -> None:
    cluster = plugin.cluster()
    session = ClusterSession(cluster, Path("none"), plugin.folder, Api().connect(cluster))
    path = await session._mcp_kubeconfig(plugin.folder)  # pyright: ignore[reportPrivateUsage]
    given = read_context(path)
    assert (given.token, given.plugin, given.server) == ("token-1", None, cluster.server)


def make_certificate(cert: Path, key: Path) -> None:
    subject = ["-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"]
    made = ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256"]
    files = ["-nodes", "-days", "2", "-keyout", str(key), "-out", str(cert)]
    subprocess.run([*made, *files, *subject], check=True, capture_output=True)


async def test_a_client_certificate_signs_in(tmp_path: Path) -> None:
    """Against a real TLS server, because the certificate is part of the handshake."""
    cert, key = tmp_path / "client.crt", tmp_path / "client.key"
    make_certificate(cert, key)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=str(cert))
    context.load_cert_chain(cert, key)
    context.verify_mode = ssl.CERT_REQUIRED
    requests: list[bytes] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        requests.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0, ssl=context)
    port = server.sockets[0].getsockname()[1]
    # As minikube writes it: names of files next to the kubeconfig.
    path = tmp_path / "config"
    body = {"server": f"https://127.0.0.1:{port}", "certificate-authority": cert.name}
    user = {"client-certificate": cert.name, "client-key": key.name}
    path.write_text(kubeconfig(user, body), encoding="utf-8")
    cluster = ClusterRegistry(tmp_path / "clusters").add(read_context(path))
    cert.unlink()  # the registered copy does not need them
    key.unlink()
    api = KubeApi(read_context(cluster.path))
    async with server:
        assert await api.get("/api") == {}
    await api.close()
    assert b"authorization" not in requests[0].lower()


async def test_a_broken_client_certificate_is_named(plugin: Plugin) -> None:
    update = {"plugin": None, "cert_pem": "x", "key_pem": "y"}
    with pytest.raises(KubeError, match="certificate"):
        await KubeApi(plugin.cluster().model_copy(update=update)).get("/api")


def test_the_registered_copy_keeps_no_empty_plugin(plugin: Plugin) -> None:
    cluster = plugin.cluster().model_copy(update={"plugin": None, "token": "t"})
    assert "exec" not in json.loads(kubeconfig_text(cluster))["users"][0]["user"]

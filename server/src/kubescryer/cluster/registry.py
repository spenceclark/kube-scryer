"""The clusters KubeScryer may use: one single-context kubeconfig each, copied in explicitly.

`~/.kube/config` is never read implicitly. Registering copies only the chosen context, so neither
the app nor the MCP server can reach any other cluster.
"""

import base64
import json
import re
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
)

_Aliased = ConfigDict(populate_by_name=True, extra="ignore")
# NAMESPACE/SERVICE:PORT, with https: before the service when Prometheus itself serves TLS.
PROMETHEUS = re.compile(r"([a-z0-9-]+)/((?:https?:)?[a-z0-9-]+:[a-z0-9-]+)")
# Where the Prometheus address lives in a kubeconfig; other tools ignore extensions they don't know.
EXTENSION = "kubescryer"
# Where a kubeconfig keeps what it wants to tell a sign-in plugin about the cluster.
PLUGIN_EXTENSION = "client.authentication.k8s.io/exec"
PLUGIN_VERSIONS = {"client.authentication.k8s.io/v1", "client.authentication.k8s.io/v1beta1"}


class ClusterError(Exception):
    """A problem with a registered cluster, in words that are safe to show."""


class _Extension(BaseModel):
    name: str
    extension: Any = None


class PluginEnv(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    value: str = Field(repr=False)


class ExecPlugin(BaseModel):
    """A program that signs in, as the `exec` part of a kubeconfig user describes it."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore", frozen=True)
    api_version: str = Field(alias="apiVersion")
    command: str
    args: list[str] = []
    env: list[PluginEnv] = []
    install_hint: str | None = Field(None, alias="installHint")
    provide_cluster_info: bool = Field(False, alias="provideClusterInfo")
    interactive_mode: str = Field("IfAvailable", alias="interactiveMode")
    cluster_config: Any = Field(None, exclude=True)

    @field_validator("args", "env", mode="before")
    @classmethod
    def _null_is_empty(cls, value: object) -> object:
        return [] if value is None else value  # kubectl writes `env: null`


class _ClusterBody(BaseModel):
    model_config = _Aliased
    server: str
    ca_data: str | None = Field(None, alias="certificate-authority-data")
    ca_file: str | None = Field(None, alias="certificate-authority")
    insecure: bool = Field(False, alias="insecure-skip-tls-verify")
    extensions: list[_Extension] = []


class _UserBody(BaseModel):
    model_config = _Aliased
    token: str | None = None
    cert_data: str | None = Field(None, alias="client-certificate-data")
    key_data: str | None = Field(None, alias="client-key-data")
    cert_file: str | None = Field(None, alias="client-certificate")
    key_file: str | None = Field(None, alias="client-key")
    plugin: ExecPlugin | None = Field(None, alias="exec")


class _ContextBody(BaseModel):
    model_config = _Aliased
    cluster: str
    user: str
    namespace: str | None = None
    extensions: list[_Extension] = []

    @property
    def prometheus(self) -> str | None:
        ours = _extension(self.extensions, EXTENSION)
        address = cast(dict[str, Any], ours).get("prometheus") if isinstance(ours, dict) else None
        return str(address) if address else None


class _NamedCluster(BaseModel):
    name: str
    cluster: _ClusterBody


class _NamedUser(BaseModel):
    name: str
    user: _UserBody


class _NamedContext(BaseModel):
    name: str
    context: _ContextBody


class _Kubeconfig(BaseModel):
    clusters: list[_NamedCluster]
    users: list[_NamedUser]
    contexts: list[_NamedContext]


class Cluster(BaseModel):
    """One registered cluster and the identity used to read it."""

    model_config = ConfigDict(frozen=True)

    name: str
    server: str
    ca_pem: str | None = None
    token: str | None = Field(None, repr=False)
    cert_pem: str | None = Field(None, repr=False)
    key_pem: str | None = Field(None, repr=False)
    plugin: ExecPlugin | None = None  # only when there is neither a token nor a certificate
    default_namespace: str | None = None
    prometheus: str | None = None
    path: Path

    @property
    def prometheus_url(self) -> str | None:
        """Prometheus through the API server's service proxy, so RBAC decides who may query it."""
        if not self.prometheus:
            return None
        namespace, service = prometheus_parts(self.prometheus)
        return f"{self.server}/api/v1/namespaces/{namespace}/services/{service}/proxy"


def prometheus_parts(address: str) -> tuple[str, str]:
    """(namespace, service as the API server names it in a proxy URL and in RBAC)."""
    match = PROMETHEUS.fullmatch(address)
    if match is None:
        raise ClusterError(f"{address!r} is not a Prometheus address: use NAMESPACE/SERVICE:PORT")
    return match[1], match[2]


def _decode(data: str | None) -> str | None:
    return base64.b64decode(data).decode() if data else None


def encode(text: str | None) -> str | None:
    return base64.b64encode(text.encode()).decode() if text else None


def _extension(extensions: list[_Extension], name: str) -> Any:
    return next((e.extension for e in extensions if e.name == name), None)


def _pem(data: str | None, file: str | None, folder: Path) -> str | None:
    """Certificate data, or the file it is in. Minikube, for one, names files."""
    if data or not file:
        return _decode(data)
    try:
        return (folder / file).read_text(encoding="utf-8")
    except OSError as e:
        raise ClusterError(f"{folder / file}, which the kubeconfig names, cannot be read") from e


def _plugin(user: _UserBody, body: _ClusterBody, context: str, folder: Path) -> ExecPlugin:
    plugin = user.plugin
    if plugin is None:
        raise ClusterError(
            f"Context {context!r} signs in in a way KubeScryer does not support. Create a "
            "read-only identity for it instead: see `kubescryer identity --help`."
        )
    if plugin.api_version not in PLUGIN_VERSIONS:
        raise ClusterError(
            f"The sign-in plugin of context {context!r} uses {plugin.api_version}, which is no "
            "longer supported. Update the plugin and create the kubeconfig again."
        )
    if plugin.interactive_mode == "Always":
        raise ClusterError(
            f"The sign-in plugin of context {context!r} asks questions in a terminal, which "
            "KubeScryer cannot answer. See `kubescryer identity --help` for another way."
        )
    command = plugin.command
    if Path(command).name != command:  # a path, which is relative to the kubeconfig
        command = str((folder / command).resolve())
    config = _extension(body.extensions, PLUGIN_EXTENSION)
    return plugin.model_copy(update={"command": command, "cluster_config": config})


def read_context(path: Path, context: str | None = None) -> Cluster:
    """Read one context. With several in the file, the caller must name one."""
    try:
        raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
        config = TypeAdapter(_Kubeconfig).validate_python(raw)
    except (OSError, yaml.YAMLError, ValidationError) as e:
        raise ClusterError(f"{path} is not a readable kubeconfig") from e
    names = [c.name for c in config.contexts]
    if context is None:
        if len(names) != 1:
            raise ClusterError(f"{path} has several contexts; name one of: {', '.join(names)}")
        context = names[0]
    try:
        chosen = next(c.context for c in config.contexts if c.name == context)
        body = next(c.cluster for c in config.clusters if c.name == chosen.cluster)
        user = next(u.user for u in config.users if u.name == chosen.user)
    except StopIteration:
        raise ClusterError(f"Context {context!r} is missing or incomplete in {path}") from None
    folder = path.parent
    cert_pem = _pem(user.cert_data, user.cert_file, folder)
    key_pem = _pem(user.key_data, user.key_file, folder)
    known = bool(user.token or (cert_pem and key_pem))
    if body.insecure:
        raise ClusterError(f"Context {context!r} skips TLS verification, which is not supported")
    if chosen.prometheus:
        prometheus_parts(chosen.prometheus)
    return Cluster(
        name=context,
        server=body.server.rstrip("/"),
        ca_pem=_pem(body.ca_data, body.ca_file, folder),
        token=user.token,
        cert_pem=cert_pem,
        key_pem=key_pem,
        plugin=None if known else _plugin(user, body, context, folder),
        default_namespace=chosen.namespace,
        prometheus=chosen.prometheus,
        path=path,
    )


def kubeconfig_text(cluster: Cluster) -> str:
    """A kubeconfig holding only this cluster."""
    body: dict[str, Any] = {
        "server": cluster.server,
        "certificate-authority-data": encode(cluster.ca_pem),
    }
    plugin = cluster.plugin
    if plugin and plugin.cluster_config is not None:
        body["extensions"] = [{"name": PLUGIN_EXTENSION, "extension": plugin.cluster_config}]
    user: dict[str, Any] = {
        "token": cluster.token,
        "client-certificate-data": encode(cluster.cert_pem),
        "client-key-data": encode(cluster.key_pem),
        "exec": plugin.model_dump(by_alias=True, exclude_none=True) if plugin else None,
    }
    extension = {"name": EXTENSION, "extension": {"prometheus": cluster.prometheus}}
    context = {
        "cluster": "cluster",
        "user": "kubescryer",
        "namespace": cluster.default_namespace,
        "extensions": [extension] if cluster.prometheus else None,
    }
    return json.dumps(  # JSON is valid YAML, and needs no emitter
        {
            "apiVersion": "v1",
            "kind": "Config",
            "current-context": cluster.name,
            "clusters": [{"name": "cluster", "cluster": without_none(body)}],
            "users": [{"name": "kubescryer", "user": without_none(user)}],
            "contexts": [{"name": cluster.name, "context": without_none(context)}],
        },
        indent=2,
    )


def without_none(values: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None}


class ClusterRegistry:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _path(self, name: str) -> Path:
        return self.directory / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', name)}.kubeconfig"

    def names(self) -> list[str]:
        return [c.name for c in self.all()]

    def all(self) -> list[Cluster]:
        if not self.directory.is_dir():
            return []
        return [read_context(p) for p in sorted(self.directory.glob("*.kubeconfig"))]

    def get(self, name: str) -> Cluster | None:
        path = self._path(name)
        if not path.is_file():
            return None
        cluster = read_context(path)
        return cluster if cluster.name == name else None

    def add(self, cluster: Cluster, name: str | None = None) -> Cluster:
        named = cluster.model_copy(update={"name": name or cluster.name})
        path = self._path(named.name)
        self.directory.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        path.write_text(kubeconfig_text(named), encoding="utf-8")
        return named.model_copy(update={"path": path})

    def remove(self, name: str) -> bool:
        path = self._path(name)
        existed = path.is_file()
        path.unlink(missing_ok=True)
        return existed

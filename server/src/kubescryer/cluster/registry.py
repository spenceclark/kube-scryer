"""The clusters KubeScryer may use: one single-context kubeconfig each, copied in explicitly.

`~/.kube/config` is never read implicitly. Registering copies only the chosen context, so neither
the app nor the MCP server can reach any other cluster.
"""

import base64
import json
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

_Aliased = ConfigDict(populate_by_name=True, extra="ignore")


class ClusterError(Exception):
    """A problem with a registered cluster, in words that are safe to show."""


class _ClusterBody(BaseModel):
    model_config = _Aliased
    server: str
    ca_data: str | None = Field(None, alias="certificate-authority-data")
    ca_file: str | None = Field(None, alias="certificate-authority")
    insecure: bool = Field(False, alias="insecure-skip-tls-verify")


class _UserBody(BaseModel):
    model_config = _Aliased
    token: str | None = None
    cert_data: str | None = Field(None, alias="client-certificate-data")
    key_data: str | None = Field(None, alias="client-key-data")


class _ContextBody(BaseModel):
    model_config = _Aliased
    cluster: str
    user: str
    namespace: str | None = None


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
    default_namespace: str | None = None
    path: Path


def _decode(data: str | None) -> str | None:
    return base64.b64decode(data).decode() if data else None


def _encode(text: str | None) -> str | None:
    return base64.b64encode(text.encode()).decode() if text else None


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
    if not user.token and not (user.cert_data and user.key_data):
        raise ClusterError(
            f"Context {context!r} signs in with a plugin or an external file. KubeScryer needs a "
            "dedicated read-only identity with a token: see `kubescryer identity --help`."
        )
    if body.insecure:
        raise ClusterError(f"Context {context!r} skips TLS verification, which is not supported")
    ca_pem = _decode(body.ca_data)
    if ca_pem is None and body.ca_file:
        ca_pem = (path.parent / body.ca_file).read_text(encoding="utf-8")
    return Cluster(
        name=context,
        server=body.server.rstrip("/"),
        ca_pem=ca_pem,
        token=user.token,
        cert_pem=_decode(user.cert_data),
        key_pem=_decode(user.key_data),
        default_namespace=chosen.namespace,
        path=path,
    )


def kubeconfig_text(cluster: Cluster) -> str:
    """A kubeconfig holding only this cluster."""
    body: dict[str, Any] = {
        "server": cluster.server,
        "certificate-authority-data": _encode(cluster.ca_pem),
    }
    user: dict[str, Any] = {
        "token": cluster.token,
        "client-certificate-data": _encode(cluster.cert_pem),
        "client-key-data": _encode(cluster.key_pem),
    }
    context = {"cluster": "cluster", "user": "kubescryer", "namespace": cluster.default_namespace}
    return json.dumps(  # JSON is valid YAML, and needs no emitter
        {
            "apiVersion": "v1",
            "kind": "Config",
            "current-context": cluster.name,
            "clusters": [{"name": "cluster", "cluster": _without_none(body)}],
            "users": [{"name": "kubescryer", "user": _without_none(user)}],
            "contexts": [{"name": cluster.name, "context": _without_none(context)}],
        },
        indent=2,
    )


def _without_none(values: dict[str, Any]) -> dict[str, Any]:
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

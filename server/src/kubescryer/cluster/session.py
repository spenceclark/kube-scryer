"""One registered cluster, ready to be read: API client, access checks, discovery, MCP server."""

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from fastmcp.client.transports import StdioTransport
from pydantic_ai.mcp import MCPToolset

from kubescryer.cluster.access import Access, Targets
from kubescryer.cluster.client import Json, KubeApi, KubeError, Listing, collection
from kubescryer.cluster.registry import Cluster

# RBAC decides what can be read. Secrets are the one exception: KubeScryer reads them itself and
# drops the values (views.secret_row), so the MCP server, which would return them, never may.
MCP_CONFIG = """\
kubeconfig = {kubeconfig}
read_only = true
toolsets = ["core"]
list_output = "table"

[[denied_resources]]
group = ""
version = "v1"
kind = "Secret"
"""
# For usage history only, so the tools that read the cluster and the ones that read Prometheus never
# share a server. Prometheus is reached through the API server, which checks this identity's RBAC.
HISTORY_CONFIG = """\
kubeconfig = {kubeconfig}
read_only = true
toolsets = ["observability/metrics"]

[toolset_configs."observability/metrics"]
prometheus_url = {prometheus}
auth_mode = "kubeconfig"
range_query_full_response = true
"""


@dataclass(frozen=True)
class ResourceType:
    group: str
    version: str
    kind: str
    plural: str
    namespaced: bool

    @property
    def is_secret(self) -> bool:
        return not self.group and self.kind == "Secret"

    @property
    def api_version(self) -> str:
        return f"{self.group}/{self.version}" if self.group else self.version


@dataclass
class Gathered(Listing):
    """Items of one resource, and an honest account of where they could not be read."""

    cluster_wide: bool = False
    readable: tuple[str, ...] = ()
    unreadable: tuple[str, ...] = ()
    namespaces_unknown: bool = False


class ClusterSession:
    def __init__(
        self, cluster: Cluster, mcp_binary: Path, work_dir: Path, api: KubeApi | None = None
    ) -> None:
        self.cluster = cluster
        self.api = api or KubeApi(cluster)
        self.access = Access(self.api, cluster.default_namespace)
        self._mcp_binary = mcp_binary
        self._work_dir = work_dir
        self._types: list[ResourceType] = []
        self._excess: list[str] | None = None

    async def excess(self) -> list[str]:
        """What the identity can do beyond what KubeScryer needs. Shown to the user, not refused."""
        if self._excess is None:
            self._excess = await self.access.excess_permissions()
        return self._excess

    async def gather(
        self, group: str, version: str, resource: str, namespace: str | None
    ) -> Gathered:
        """List a namespaced resource wherever it may be read. The only way tools list things."""
        targets = await self.access.targets(group, resource, namespace)
        result = gathered(targets)
        places: list[str | None] = [None] if targets.cluster_wide else list(targets.readable)
        for place in places:
            listing = await self.api.list(collection(group, version, resource, place))
            result.items += listing.items
            result.truncated = result.truncated or listing.truncated
        return result

    async def resource_type(self, kind: str, api_version: str | None) -> ResourceType:
        """Find a kind by name. Built-in groups win over custom ones when the name is shared."""
        wanted = kind.strip().lower()
        if not self._types:
            self._types = await self._discover()
        for found in self._types:
            if wanted in {found.kind.lower(), found.plural} and api_version in {
                None,
                found.api_version,
            }:
                return found
        raise KubeError(404, f"This cluster has no resource kind {kind!r}")

    async def _discover(self) -> list[ResourceType]:
        core = _types("", "v1", await self.api.get("/api/v1"))
        groups = cast(list[Json], (await self.api.get("/apis")).get("groups") or [])
        found: list[ResourceType] = []
        for group in groups:
            name = str(group["name"])
            version = str(group["preferredVersion"]["version"])
            try:
                found += _types(name, version, await self.api.get(f"/apis/{name}/{version}"))
            except KubeError:
                continue  # an aggregated API that is down must not hide all the others
        found.sort(key=lambda t: "." in t.group and not t.group.endswith(".k8s.io"))
        return core + found

    @asynccontextmanager
    async def mcp(self, *, history: bool = False) -> AsyncGenerator[MCPToolset]:
        """The Kubernetes MCP server for one tool call (it starts in about 0.2 s).

        It gets this cluster's kubeconfig and an empty home, so no other context is reachable.
        With `history` it can query this cluster's Prometheus and nothing else.
        """
        if not self._mcp_binary.is_file():
            raise KubeError(0, "The Kubernetes MCP server is not installed; see the README")
        home = self._work_dir / "home"
        home.mkdir(parents=True, exist_ok=True)
        kubeconfig = self.cluster.path.resolve().as_posix()
        if history:
            config = self._work_dir / f"{self.cluster.path.stem}.history.toml"
            url = f"'{self.cluster.prometheus_url}'"
            body = HISTORY_CONFIG.format(kubeconfig=f"'{kubeconfig}'", prometheus=url)
        else:
            config = self._work_dir / f"{self.cluster.path.stem}.toml"
            body = MCP_CONFIG.format(kubeconfig=f"'{kubeconfig}'")
        config.write_text(body, encoding="utf-8")
        env = {"KUBECONFIG": kubeconfig, "HOME": str(home), "USERPROFILE": str(home)}
        env |= {k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMPDIR") if k in os.environ}
        transport = StdioTransport(
            str(self._mcp_binary), ["--config", str(config)], env=env, keep_alive=False
        )
        toolset = MCPToolset(transport, tool_error_behavior="failed")
        async with toolset:
            yield toolset


def gathered(targets: Targets) -> Gathered:
    return Gathered(
        cluster_wide=targets.cluster_wide,
        readable=targets.readable,
        unreadable=targets.unreadable,
        namespaces_unknown=targets.namespaces_unknown,
    )


def _types(group: str, version: str, body: Json) -> list[ResourceType]:
    return [
        ResourceType(group, version, str(r["kind"]), str(r["name"]), r.get("namespaced") is True)
        for r in cast(list[Json], body.get("resources") or [])
        if "/" not in str(r["name"]) and "list" in cast(list[str], r.get("verbs") or [])
    ]

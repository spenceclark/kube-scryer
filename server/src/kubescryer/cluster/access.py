"""What the identity may read, checked before every cluster-wide question.

This exists because kubernetes-mcp-server answers an all-namespaces list from a namespace-scoped
identity with one namespace's data and reports success. Nothing in KubeScryer may make such a call
without `Access.targets` saying it is allowed cluster-wide.
"""

import asyncio
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, cast

from kubescryer.cluster.client import Json, KubeApi, KubeError

CACHE_SECONDS = 60
READ_VERBS = {"get", "list", "watch"}
# Reviews of one's own access are POSTs that create nothing; every user has them.
REVIEW_GROUPS = {"authorization.k8s.io", "authentication.k8s.io"}
CORE_SECRETS = {"secrets", "*"}
DIRECT_QUESTIONS = [
    ("list", "", "secrets"),
    ("create", "", "pods"),
    ("patch", "apps", "deployments"),
    ("delete", "", "namespaces"),
]


@dataclass(frozen=True)
class Targets:
    """Where one kind of resource can be read for one request."""

    cluster_wide: bool
    readable: tuple[str, ...]
    unreadable: tuple[str, ...] = ()
    namespaces_unknown: bool = False  # namespaces could not be listed, so others may exist


class Access:
    def __init__(self, api: KubeApi, default_namespace: str | None) -> None:
        self._api = api
        self._default_namespace = default_namespace
        self._decisions: dict[tuple[str, str, str], tuple[float, bool]] = {}
        self._names: tuple[float, list[str], bool] | None = None
        self._gate = asyncio.Semaphore(10)

    async def namespaces(self) -> tuple[list[str], bool]:
        """(names, complete). Incomplete when the identity may not list namespaces."""
        if self._names and time.monotonic() - self._names[0] < CACHE_SECONDS:
            return self._names[1], self._names[2]
        try:
            listing = await self._api.list("/api/v1/namespaces")
            names, complete = sorted(str(n["metadata"]["name"]) for n in listing.items), True
        except KubeError as e:
            if e.status != 403:
                raise
            names, complete = [self._default_namespace or "default"], False
        self._names = (time.monotonic(), names, complete)
        return names, complete

    async def can_list(self, group: str, resource: str, namespace: str | None) -> bool:
        key = (group, resource, namespace or "")
        cached = self._decisions.get(key)
        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        attributes = {"verb": "list", "group": group, "resource": resource}
        if namespace:
            attributes["namespace"] = namespace
        async with self._gate:
            status = await self._api.review(
                "SelfSubjectAccessReview", {"resourceAttributes": attributes}
            )
        allowed = status.get("allowed") is True
        self._decisions[key] = (time.monotonic(), allowed)
        return allowed

    async def targets(self, group: str, resource: str, namespace: str | None) -> Targets:
        """Where `resource` can be read: one namespace, or everywhere when `namespace` is None."""
        if namespace:
            ok = await self.can_list(group, resource, namespace)
            return Targets(False, (namespace,) if ok else (), () if ok else (namespace,))
        if await self.can_list(group, resource, None):
            return Targets(True, ())
        names, complete = await self.namespaces()
        allowed = await asyncio.gather(*(self.can_list(group, resource, n) for n in names))
        pairs = list(zip(names, allowed, strict=True))
        return Targets(
            False,
            tuple(n for n, ok in pairs if ok),
            tuple(n for n, ok in pairs if not ok),
            namespaces_unknown=not complete,
        )

    async def excess_permissions(self) -> list[str]:
        """What this identity could do beyond reading, and whether it can read Secret values."""
        names, _ = await self.namespaces()

        async def rules(namespace: str) -> tuple[str, Json]:
            async with self._gate:
                return namespace, await self._api.review(
                    "SelfSubjectRulesReview", {"namespace": namespace}
                )

        found: set[str] = set()
        for _, status in await asyncio.gather(*(rules(n) for n in names)):
            found.update(_excess(cast(list[Json], status.get("resourceRules") or [])))
        # Rules can be incomplete with webhook authorizers (EKS, GKE), so also ask directly.
        for verb, group, resource in DIRECT_QUESTIONS:
            attributes = {"verb": verb, "group": group, "resource": resource}
            status = await self._api.review(
                "SelfSubjectAccessReview", {"resourceAttributes": attributes}
            )
            if status.get("allowed") is True:
                found.add(f"{verb} {resource}" if verb != "list" else "read Secrets")
        return sorted(found)


def _strings(value: Any) -> set[str]:
    return {str(v) for v in cast(Iterable[object], value or [])}


def _excess(rules: list[Json]) -> Iterable[str]:
    for rule in rules:
        groups = _strings(rule.get("apiGroups"))
        verbs, resources = _strings(rule.get("verbs")), _strings(rule.get("resources"))
        if groups and groups <= REVIEW_GROUPS:
            continue
        if "*" in verbs and "*" in resources and "*" in groups:
            yield "do anything in the cluster"
        elif writes := verbs - READ_VERBS:
            yield f"{'/'.join(sorted(writes))} {', '.join(sorted(resources))}"
        if groups & {"", "*"} and resources & CORE_SECRETS:
            yield "read Secrets"

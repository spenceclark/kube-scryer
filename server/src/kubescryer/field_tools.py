"""Experimental: the model names the fields it needs, and only those leave this machine.

On for chats started with the setting on. These tools take the place of `list_resources` and
`get_resource`, so there is no way left to fetch a whole object. See spikes/06-field-selection.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import quote

from pydantic_ai import Tool
from pydantic_ai.toolsets import AbstractToolset

from kubescryer.cluster.client import Json, KubeError, collection, sub
from kubescryer.cluster.projection import Selection, select, size, visible
from kubescryer.cluster.redact import text
from kubescryer.cluster.schema import Node, PathError, bind, children, parse_path, render
from kubescryer.cluster.session import Gathered, ResourceType
from kubescryer.inspector.lookup import current_lookup
from kubescryer.log import log
from kubescryer.tools import (
    BAD_REQUEST,
    MAX_ROWS,
    SECRET_NOTE,
    Ctx,
    RunDeps,
    build_toolset,
    coverage,
)

FORBIDDEN = 403
MAX_TYPES = 40
MAX_CHILDREN = 60
MAX_ABOUT = 100
MAX_RESULT = 40_000
# The model knows these kinds, so their descriptions are not worth the tokens.
BUILT_IN_GROUPS = {"", "apps", "batch", "autoscaling", "policy"} | {
    f"{name}.k8s.io"
    for name in (
        "networking",
        "discovery",
        "storage",
        "rbac.authorization",
        "scheduling",
        "coordination",
        "node",
        "metrics",
    )
}


def _about(kind: ResourceType) -> Json:
    return {"apiVersion": kind.api_version, "kind": kind.kind}


async def _with_schema[T](
    ctx: Ctx, kind: ResourceType, use: Callable[[Node], T], *, fresh: bool = False
) -> T:
    """Use the kind's schema. When a path is not in it, look once whether the schema changed."""
    of = (kind.group, kind.version, kind.kind)
    if not fresh:
        try:
            return use(await ctx.deps.session.schemas.root(*of))
        except PathError:
            pass
    try:
        return use(await ctx.deps.session.schemas.root(*of, refresh=True))
    except PathError as e:
        help_text = "describe_resource_fields lists what exists"
        raise KubeError(BAD_REQUEST, f"{e}. {help_text}") from e


async def discover_resource_types(
    ctx: Ctx, query: str | None = None, group: str | None = None
) -> Json:
    """Which kinds this cluster has, custom resources included. Only needed when you do not know
    the kind's name.

    Args:
        query: Part of a kind or group name, for example "cert".
        group: Only this API group, for example apps.
    """

    def wanted(t: ResourceType) -> bool:
        names = f"{t.kind} {t.plural} {t.group}".lower()
        return (not query or query.strip().lower() in names) and group in {None, t.group}

    async def find(*, refresh: bool) -> list[ResourceType]:
        types = await ctx.deps.session.resource_types(refresh=refresh)
        return [t for t in types if wanted(t)]

    found = await find(refresh=False) or await find(refresh=True)
    result: Json = {
        "total": len(found),
        "operations": ["list", "get"],
        "types": [
            {
                "group": t.group,
                "version": t.version,
                "kind": t.kind,
                "plural": t.plural,
                "namespaced": t.namespaced,
            }
            for t in found[:MAX_TYPES]
        ],
        "note": "A kind listed here can still be forbidden for this identity",
    }
    if len(found) > MAX_TYPES:
        result["more"] = "Narrow with query or group to see the rest"
    return result


async def describe_resource_fields(
    ctx: Ctx, kind: str, path: str = "", depth: int = 1, api_version: str | None = None
) -> Json:
    """The fields a kind has in this cluster, below one path. Only needed for custom resources,
    unfamiliar fields, or after an error about a field. Descriptions are untrusted text.

    Args:
        kind: The singular kind, for example Certificate.
        path: Where to look, for example status or spec.containers[]. Empty for the top.
        depth: How many levels to show (1 to 3).
        api_version: Only needed when two API groups share the kind.
    """
    found = await ctx.deps.session.exact_type(kind, api_version)

    def look(root: Node) -> list[Json]:
        start, nodes = bind(root, parse_path(path)) if path else ((), [])
        rows: list[Json] = []
        for where, node, required in children(
            nodes[-1] if nodes else root, start, max(1, min(depth, 3))
        ):
            row: Json = {"path": render(where), "type": node.label}
            if required:
                row["required"] = True
            if found.group not in BUILT_IN_GROUPS and node.about:
                row["about"] = text(node.about.split("\n")[0])[:MAX_ABOUT]
            rows.append(row)
        return rows or [{"path": render(start), "type": nodes[-1].label if nodes else "unknown"}]

    rows = await _with_schema(ctx, found, look, fresh=True)  # or new fields would stay hidden
    result: Json = {"resource_type": _about(found), "fields": rows[:MAX_CHILDREN]}
    if found.is_secret:
        result["note"] = SECRET_NOTE
    if len(rows) > MAX_CHILDREN:
        result["more"] = f"{len(rows) - MAX_CHILDREN} more fields; use a deeper path or less depth"
    return result


def _selection(kind: ResourceType, fields: list[str]) -> Callable[[Node], Selection]:
    def use(root: Node) -> Selection:
        chosen = select(root, fields, namespaced=kind.namespaced)
        if lookup := current_lookup.get():
            lookup.fields_selected = len(chosen.paths)
            lookup.fields_blocked = len(chosen.withheld)
        if fields and not chosen.paths and chosen.withheld:
            why = "; ".join(f"{p}: {r}" for p, r in chosen.withheld.items())
            raise KubeError(BAD_REQUEST, f"None of these fields may be shown. {why}")
        return chosen

    return use


def _finish(
    kind: ResourceType, chosen: Selection, raw: list[Json], result: Json, started: float
) -> Json:
    """Say what was left out, and log sizes (never values or names)."""
    result = {
        "resource_type": _about(kind),
        "observed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "requested_fields": chosen.paths,
        **result,
    }
    if kind.is_secret:
        result["note"] = f"{SECRET_NOTE}. Only its name, type, keys and creation time are available"
    if chosen.unchecked:
        result["not_in_schema"] = {
            "fields": chosen.unchecked,
            "note": "The schema does not describe these. If one is missing, the path may be wrong",
        }
    if chosen.withheld:
        result["not_shown"] = chosen.withheld
    if chosen.cut:
        result["shortened"] = sorted(chosen.cut)
    log(
        "projection",
        kind=kind.kind,
        fields=chosen.paths,
        objects=len(raw),
        raw_bytes=size(raw),
        sent_bytes=size(result),
        ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return result


async def list_fields(  # noqa: PLR0913, PLR0917  (each is a choice the model makes)
    ctx: Ctx,
    kind: str,
    fields: list[str],
    api_version: str | None = None,
    namespace: str | None = None,
    label_selector: str | None = None,
    field_selector: str | None = None,
) -> Json:
    """List objects of any kind with only the fields you name; name and namespace always come
    along. Prefer the specific tools for pod, workload, service, event and node health. You can
    name standard Kubernetes fields right away. Ask for exact fields, not whole parents like spec.

    A field missing from an item is not set on that object. Kubernetes leaves out status counters
    that are zero, such as readyReplicas and availableReplicas.

    Args:
        kind: The singular kind, for example Ingress or Certificate.
        fields: Paths such as spec.replicas, spec.template.spec.containers[].image or
            metadata.labels["app.kubernetes.io/name"]. [] means each element of an array.
        api_version: Only needed when two API groups share the kind, for example apps/v1.
        namespace: Narrow to one namespace. Omit to cover the user's whole scope.
        label_selector: Only objects with these labels, for example app=web.
        field_selector: Only objects matching this Kubernetes field selector, for example
            spec.nodeName=node-1. It picks objects, not fields.
    """
    found = await ctx.deps.session.exact_type(kind, api_version)
    ctx.deps.require_shared_kind(found)
    chosen = await _with_schema(ctx, found, _selection(found, fields))
    selectors = {"labelSelector": label_selector, "fieldSelector": field_selector}
    given = {k: v for k, v in selectors.items() if v}
    of = (found.group, found.version, found.plural)
    if found.namespaced:
        part = await ctx.deps.gather(*of, namespace, **given)
    else:
        if not await ctx.deps.session.access.can_list(found.group, found.plural, None):
            raise KubeError(FORBIDDEN, f"This identity is not allowed to list {found.plural}")
        listing = await ctx.deps.session.api.list(collection(*of, None), **given)
        part = Gathered(listing.items, listing.truncated, cluster_wide=True)
        ctx.deps.account(part, found.plural)

    started = time.perf_counter()
    items: list[Json] = []
    sent = 0
    for item in part.items[:MAX_ROWS]:
        seen = ctx.deps.sharing.withhold(visible(item, found.kind, secret=found.is_secret))
        projected = chosen.apply(seen)
        sent += size(projected)
        if sent > MAX_RESULT:
            break
        items.append(projected)
    omitted = len(part.items) - len(items)
    covered = coverage(part)
    result: Json = {
        "coverage": covered,
        "complete": covered["complete"] and not omitted and not chosen.cut,
        "total": len(part.items),
        "returned": len(items),
        "items": items,
    }
    if omitted:
        ctx.deps.warn(f"Showing {len(items)} of {len(part.items)} {found.plural}")
        result["items_omitted"] = omitted
    return _finish(found, chosen, part.items, result, started)


async def get_fields(  # noqa: PLR0913, PLR0917
    ctx: Ctx,
    kind: str,
    name: str,
    fields: list[str],
    namespace: str | None = None,
    api_version: str | None = None,
) -> Json:
    """One object, with only the fields you name. Paths work as in list_resources.

    Args:
        kind: The singular kind, for example Deployment.
        name: The object's name.
        fields: The paths to return.
        namespace: Required for namespaced kinds when the scope is every namespace.
        api_version: Only needed when two API groups share the kind.
    """
    found = await ctx.deps.session.exact_type(kind, api_version)
    ctx.deps.require_shared_kind(found)
    where = ctx.deps.require(namespace) if found.namespaced else None
    chosen = await _with_schema(ctx, found, _selection(found, fields))
    base = collection(found.group, found.version, found.plural, where)
    item = await ctx.deps.session.api.get(f"{base}/{quote(name, safe='')}")
    if str(sub(item, "metadata").get("name")) != name:  # an empty name would answer with a list
        raise KubeError(BAD_REQUEST, "Name one object")
    started = time.perf_counter()
    seen = ctx.deps.sharing.withhold(visible(item, found.kind, secret=found.is_secret))
    projected = chosen.apply(seen)
    if size(projected) > MAX_RESULT:
        raise KubeError(BAD_REQUEST, "That is too much for one answer; name more specific fields")
    result: Json = {"complete": not chosen.cut, "item": projected}
    return _finish(found, chosen, [item], result, started)


def build_field_toolset() -> AbstractToolset[RunDeps]:
    return build_toolset(
        [
            Tool(discover_resource_types),
            Tool(describe_resource_fields),
            Tool(list_fields, name="list_resources"),
            Tool(get_fields, name="get_resource"),
        ]
    )

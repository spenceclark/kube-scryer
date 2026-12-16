"""Usage over time, from a Prometheus inside the cluster.

The Kubernetes MCP server runs the query, through the API server's service proxy. Prometheus has no
notion of namespaces a caller may see, so whoever may query it sees every namespace. The queries are
therefore built here, from a fixed set, and always carry the namespaces this identity may read. The
model never writes PromQL.
"""

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.mcp import MCPToolset

from kubescryer.cluster.client import Json, KubeError
from kubescryer.cluster.session import ClusterSession, Gathered, gathered
from kubescryer.inspector.lookup import note_mcp

type Measure = Literal["cpu", "memory", "restarts", "available_replicas"]
type GroupBy = Literal["workload", "pod", "namespace"]

MAX_POINTS = 48
MAX_SERIES = 10
MIN_MINUTES, MAX_MINUTES = 5, 14 * 24 * 60
MIN_STEP = 60
# rate() needs a few samples in its window, and scrapes are up to a minute apart.
MIN_RATE_WINDOW = 240
NOT_CONFIGURED = (
    "No Prometheus is configured for this cluster, so KubeScryer only knows the current state. "
    "Add the cluster again with --prometheus to give it history."
)


@dataclass(frozen=True)
class Query:
    """One PromQL expression, and the resource whose RBAC decides which namespaces it may cover."""

    group: str
    resource: str
    metric: str
    by_pod: bool
    expression: Callable[[str, int], str]  # (namespace matcher, step in seconds)


def _cpu(where: str, step: int) -> str:
    window = max(step, MIN_RATE_WINDOW)
    metric = f'container_cpu_usage_seconds_total{{{where},container!=""}}'
    return f"1000 * sum by (namespace, pod) (rate({metric}[{window}s]))"


def _memory(where: str, step: int) -> str:
    # A restarted container is a new series, so take its peak before adding containers up.
    metric = f'container_memory_working_set_bytes{{{where},container!=""}}'
    peak = f"max by (namespace, pod, container) (max_over_time({metric}[{step}s]))"
    return f"sum by (namespace, pod) ({peak}) / 1048576"


def _restarts(where: str, step: int) -> str:
    # The difference between two readings, not increase(): that misses a restart that falls between
    # the last sample of one interval and the first of the next. A pod with no earlier reading
    # counts from its first one, so restarts from before Prometheus started are never shown as new.
    metric = f"kube_pod_container_status_restarts_total{{{where}}}"
    by = "max by (namespace, pod, container)"
    now = f"{by} (last_over_time({metric}[{step}s]))"
    before = f"{by} (last_over_time({metric}[{max(step, 600)}s] offset {step}s))"
    first = f"{by} (min_over_time({metric}[{step}s]))"
    return f"sum by (namespace, pod) (clamp_min({now} - {before}, 0) or ({now} - {first}))"


def _replicas(kind: str, metric: str) -> Query:
    def expression(where: str, _step: int) -> str:
        source = f"max by (namespace, {kind}) ({metric}{{{where}}})"
        return f'label_replace({source}, "workload", "$1", "{kind}", "(.+)")'

    return Query("apps", f"{kind}s", metric, False, expression)


PODS_USAGE = ("metrics.k8s.io", "pods")  # the permission live usage needs, so history needs it too
QUERIES: dict[str, tuple[Query, ...]] = {
    "cpu": (Query(*PODS_USAGE, "container_cpu_usage_seconds_total", True, _cpu),),
    "memory": (Query(*PODS_USAGE, "container_memory_working_set_bytes", True, _memory),),
    "restarts": (Query("", "pods", "kube_pod_container_status_restarts_total", True, _restarts),),
    "available_replicas": (
        _replicas("deployment", "kube_deployment_status_replicas_available"),
        _replicas("statefulset", "kube_statefulset_status_replicas_available"),
        _replicas("daemonset", "kube_daemonset_status_number_available"),
    ),
}
UNITS = {
    "cpu": "millicores",
    "memory": "MiB",
    "restarts": "restarts in each interval",
    "available_replicas": "replicas",
}
MEANING = {
    "cpu": "average over each interval, at least 4 minutes wide",
    "memory": "peak working set in each interval",
    "restarts": "container restarts during each interval, as far as Prometheus saw them",
    "available_replicas": "value at each time",
}


def _with_workload(expression: str, where: str, step: int) -> str:
    """Add the owning workload to each pod, named as views.owner names it."""
    owners = f'kube_pod_owner{{{where},owner_is_controller!="false"}}'
    owners = f"max_over_time({owners}[{max(step, MIN_RATE_WINDOW)}s])"
    owners = f'label_replace({owners}, "workload", "$1", "pod", "(.+)")'
    owners = f'label_join({owners}, "owner", "/", "owner_kind", "owner_name")'
    for pattern in ("[^/<]+/(.+)", "ReplicaSet/(.+)-[^-]+", "Job/(.+)-[0-9]{8,}"):
        owners = f'label_replace({owners}, "workload", "$1", "owner", "{pattern}")'
    owners = f"max by (namespace, pod, workload) ({owners})"
    return f"({expression}) * on (namespace, pod) group_left (workload) {owners}"


def build(query: Query, group_by: str, namespaces: tuple[str, ...] | None, step: int) -> str:
    """The PromQL for one query. `namespaces` None means the identity may read them all."""
    if namespaces is None:
        where = 'namespace!=""'
    else:
        if not namespaces or not all(re.fullmatch(r"[a-z0-9-]+", n) for n in namespaces):
            raise ValueError(namespaces)
        where = f'namespace=~"{"|".join(namespaces)}"'
    expression = query.expression(where, step)
    if not query.by_pod:
        return expression
    if group_by == "namespace":
        return f"sum by (namespace) ({expression})"
    return _with_workload(expression, where, step)


@dataclass(frozen=True)
class Window:
    start: int
    step: int
    points: int

    @property
    def times(self) -> list[int]:
        return [self.start + i * self.step for i in range(self.points)]


def window(minutes: int, now: datetime) -> Window:
    """At most MAX_POINTS + 1 times, ending this minute: the latest samples matter most."""
    seconds = max(MIN_MINUTES, min(minutes, MAX_MINUTES)) * 60
    step = max(MIN_STEP, math.ceil(seconds / MAX_POINTS / 60) * 60)
    count = seconds // step
    end = int(now.timestamp()) // 60 * 60
    return Window(end - count * step, step, count + 1)


def _stamp(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _run(mcp: MCPToolset, promql: str, span: Window) -> list[Json] | None:
    """The series, or None when Prometheus has never heard of one of the metrics."""
    arguments = {
        "query": promql,
        "start": _stamp(span.start),
        "end": _stamp(span.times[-1]),
        "step": f"{span.step}s",
    }
    try:
        raw: object = await mcp.direct_call_tool("execute_range_query", arguments)
        note_mcp(raw)
    except ToolFailed as e:
        if "does not exist in the metrics backend" in str(e):
            return None
        raise KubeError(0, _reason(str(e))) from e
    body = cast(Json, raw) if isinstance(raw, dict) else {}
    found = body.get("result")
    # An empty answer leaves `result` out. Any other shape is an error, never "nothing happened".
    if found is None and body.get("resultType") == "matrix":
        return []
    if not isinstance(found, list):
        raise KubeError(0, "Prometheus gave an answer KubeScryer cannot read")
    return cast(list[Json], found)


def _reason(message: str) -> str:
    """Why a query failed, without the API server's address."""
    lowered = message.lower()
    if "forbidden" in lowered or "403" in lowered:
        return "This identity is not allowed to query Prometheus (get on services/proxy)"
    if "not found" in lowered or "no endpoints" in lowered or "503" in lowered:
        return "The configured Prometheus service was not found or is not running"
    if "guardrail" in lowered or "cardinality" in lowered or "exceeds" in lowered:
        return "The query would read too much; choose one namespace or a shorter period"
    return "Prometheus could not answer the query"


def _number(value: float, measure: str) -> float | int:
    if measure in {"restarts", "available_replicas"}:
        return round(value)
    return round(value, 1 if value < 10 else None)


def _points(values: Iterable[list[Any]], span: Window, measure: str) -> list[float | int | None]:
    """Values on the window's grid. A missing sample stays null: unknown is not zero."""
    grid: list[float | int | None] = [None] * span.points
    for at, value in values:
        index = round((float(at) - span.start) / span.step)
        if 0 <= index < span.points and math.isfinite(float(value)):
            grid[index] = _number(float(value), measure)
    return grid


def _summary(points: list[float | int | None], span: Window, measure: str) -> Json:
    known = [(v, t) for v, t in zip(points, span.times, strict=True) if v is not None]
    values = [v for v, _ in known]
    peak, at = max(known, key=lambda pair: pair[0])
    result: Json = {"peak": peak, "peak_at": _stamp(at)}
    if measure == "restarts":
        return result | {"total": sum(values)}
    average = _number(sum(values) / len(values), measure if measure != "available_replicas" else "")
    return result | {
        "lowest": min(values),
        "average": average,
        "first": values[0],
        "latest": values[-1],
    }


def _merge(series: list[Json], keys: tuple[str, ...], span: Window) -> dict[tuple[str, ...], Any]:
    """Add up series that share the labels we group by."""
    merged: dict[tuple[str, ...], dict[float, float]] = {}
    for one in series:
        labels = cast(dict[str, str], one.get("metric") or {})
        into = merged.setdefault(tuple(labels.get(k, "") for k in keys), {})
        for at, value in cast(list[list[Any]], one.get("values") or []):
            number = float(value)
            if math.isfinite(number):
                into[float(at)] = into.get(float(at), 0.0) + number
    return {k: [[at, v] for at, v in sorted(points.items())] for k, points in merged.items()}


async def _collect(
    session: ClusterSession,
    measure: str,
    group_by: str,
    planned: list[tuple[Query, tuple[str, ...] | None]],
    span: Window,
) -> list[Json]:
    """Every series the planned queries return, and only from the namespaces they may cover."""
    series: list[Json] = []
    answered = False
    async with session.mcp(history=True) as mcp:
        for query, allowed in planned:
            found = await _run(mcp, build(query, group_by, allowed, span.step), span)
            answered = answered or found is not None
            series += [
                s
                for s in found or []
                if allowed is None or s.get("metric", {}).get("namespace") in allowed
            ]
    if not answered:  # the server does not say which metric is missing in a way we can pass on
        needs = {q.metric for q, _ in planned}
        if group_by != "namespace" and measure != "available_replicas":
            needs.add("kube_pod_owner")
        raise KubeError(404, f"This Prometheus does not collect {' or '.join(sorted(needs))}")
    return series


async def read(  # noqa: PLR0913  (each is a choice the caller makes)
    session: ClusterSession,
    measure: Measure,
    *,
    namespace: str | None,
    group_by: GroupBy = "workload",
    name: str | None = None,
    minutes: int = 60,
    top: int = 5,
    now: datetime | None = None,
) -> tuple[Json, list[tuple[Gathered, str]]]:
    """Chart-ready series, and what could not be read, for the caller to report."""
    if not session.cluster.prometheus:
        raise KubeError(404, NOT_CONFIGURED)
    if measure == "available_replicas":
        group_by = "workload"
    span = window(minutes, now or datetime.now(UTC))
    parts: list[tuple[Gathered, str]] = []
    planned: list[tuple[Query, tuple[str, ...] | None]] = []
    for query in QUERIES[measure]:
        targets = await session.access.targets(query.group, query.resource, namespace)
        parts.append((gathered(targets), query.resource))
        if targets.cluster_wide:
            planned.append((query, None))
        elif targets.readable:
            planned.append((query, targets.readable))

    series = await _collect(session, measure, group_by, planned, span) if planned else []
    if name:
        series = [
            s for s in series if name in {s["metric"].get("workload"), s["metric"].get("pod")}
        ]
    keys = {"workload": ("namespace", "workload"), "pod": ("namespace", "pod", "workload")}.get(
        group_by, ("namespace",)
    )
    rows: list[Json] = []
    for labels, values in _merge(series, keys, span).items():
        points = _points(values, span, measure)
        if all(p is None for p in points):
            continue
        row = dict(zip(keys, labels, strict=True)) | _summary(points, span, measure)
        rows.append(row | {"values": points})
    rows.sort(key=lambda r: (-(r.get("total", r["peak"])), str(r)))
    shown = rows[: max(1, min(top, MAX_SERIES))]
    times = span.times
    pattern = "%H:%M" if times[-1] - times[0] <= 24 * 3600 else "%m-%d %H:%M"
    result: Json = {
        "measure": measure,
        "unit": UNITS[measure],
        "each_value_is": MEANING[measure],
        "group_by": group_by,
        "from": _stamp(times[0]),
        "to": _stamp(times[-1]),
        "interval_minutes": span.step // 60,
        "series_found": len(rows),
        "series_omitted": len(rows) - len(shown),
        "labels_utc": [datetime.fromtimestamp(t, UTC).strftime(pattern) for t in times],
        "series": shown,
    }
    first = min((i for r in rows for i, v in enumerate(r["values"]) if v is not None), default=None)
    if first:
        result["no_samples_before"] = _stamp(times[first])
        result["note"] = (
            "Prometheus has nothing for these series before no_samples_before: it started later, "
            "or they did not exist. That is unknown, not zero."
        )
    return result, parts

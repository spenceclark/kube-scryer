"""Pure functions from Kubernetes objects to the compact rows the model reads."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, cast

from kubescryer.cluster.client import Json, sub
from kubescryer.cluster.quantity import parse
from kubescryer.cluster.redact import text

BAD_WAITING = {"ContainerCreating", "PodInitializing"}


def compact(row: Json) -> Json:
    """Drop absent values; keep 0, False and the empty list, which mean something."""
    return {k: v for k, v in row.items() if v is not None and v != ""}


def dicts(value: Any) -> list[Json]:
    return cast(list[Json], value or [])


def meta(item: Json) -> Json:
    return sub(item, "metadata")


def key(item: Json) -> tuple[str, str]:
    return str(meta(item).get("namespace", "")), str(meta(item)["name"])


def owner(pod: Json) -> tuple[str | None, str | None]:
    """(kind, name) of the workload a person would name, not the ReplicaSet or Job in between."""
    refs = dicts(meta(pod).get("ownerReferences"))
    ref = next((r for r in refs if r.get("controller")), None)
    if ref is None:
        return None, None
    kind, name = str(ref["kind"]), str(ref["name"])
    template_hash = sub(meta(pod), "labels").get("pod-template-hash")
    if kind == "ReplicaSet" and template_hash and name.endswith(f"-{template_hash}"):
        return "Deployment", name.removesuffix(f"-{template_hash}")
    if kind == "Job" and re.search(r"-\d{8,}$", name):
        return "CronJob", name.rsplit("-", 1)[0]
    return kind, name


def _container_status(statuses: list[Json]) -> str | None:
    for status in statuses:
        state = sub(status, "state")
        if reason := sub(state, "waiting").get("reason"):
            return str(reason)
        if ended := state.get("terminated"):
            return str(ended.get("reason") or f"ExitCode:{ended.get('exitCode')}")
    return None


def pod_status(pod: Json) -> str:
    """The word kubectl shows in its STATUS column."""
    status = sub(pod, "status")
    if meta(pod).get("deletionTimestamp"):
        return "Terminating"
    if status.get("reason"):
        return str(status["reason"])
    pending_init = [
        s
        for s in dicts(status.get("initContainerStatuses"))
        if not s.get("started") and sub(sub(s, "state"), "terminated").get("exitCode") != 0
    ]
    if pending_init:
        reason = _container_status(pending_init[:1])
        return f"Init:{reason}" if reason and reason not in BAD_WAITING else "Init"
    unready = [s for s in dicts(status.get("containerStatuses")) if not s.get("ready")]
    return _container_status(unready) or str(status.get("phase", "Unknown"))


def _pod_reason(pod: Json) -> str | None:
    """Why the pod is not ready, or why it last died."""
    status = sub(pod, "status")
    for s in dicts(status.get("initContainerStatuses")) + dicts(status.get("containerStatuses")):
        waiting = sub(sub(s, "state"), "waiting")
        last = sub(sub(s, "lastState"), "terminated")
        if last:
            return f"{s['name']}: last exit {last.get('exitCode')} ({last.get('reason')})"
        if exit_code := sub(sub(s, "state"), "terminated").get("exitCode"):
            return f"{s['name']}: exit {exit_code}"
        if waiting.get("message"):
            return text(str(waiting["message"]))[:200]
    for condition in dicts(status.get("conditions")):
        if condition.get("status") == "False" and condition.get("message"):
            return text(str(condition["message"]))[:200]
    return None


def is_ready(pod: Json) -> bool:
    conditions = dicts(sub(pod, "status").get("conditions"))
    return any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)


def pod_row(pod: Json) -> Json:
    namespace, name = key(pod)
    status = sub(pod, "status")
    ready, word = is_ready(pod), pod_status(pod)
    restarts = sum(int(s.get("restartCount", 0)) for s in dicts(status.get("containerStatuses")))
    done = word in {"Succeeded", "Completed"}
    return compact(
        {
            "name": name,
            "namespace": namespace,
            "status": word,
            "ready": ready,
            "restarts": restarts,
            "reason": None if done or (ready and not restarts) else _pod_reason(pod),
            "owner": owner(pod)[1],
            "node": sub(pod, "spec").get("nodeName"),
            "started": status.get("startTime"),
        }
    )


def pod_has_problem(row: Json) -> bool:
    return not row["ready"] and row["status"] not in {"Succeeded", "Completed"}


def _conditions(item: Json) -> dict[str, Json]:
    return {str(c["type"]): c for c in dicts(sub(item, "status").get("conditions"))}


def _messages(conditions: dict[str, Json], *unhealthy: tuple[str, str]) -> str | None:
    found = [
        f"{c.get('reason')}: {c.get('message')}"
        for kind, state in unhealthy
        if (c := conditions.get(kind)) and c.get("status") == state
    ]
    return text("; ".join(found))[:400] or None


def workload_row(kind: str, item: Json) -> Json:
    namespace, name = key(item)
    spec, status = sub(item, "spec"), sub(item, "status")
    conditions = _conditions(item)
    row: Json = {"kind": kind, "name": name, "namespace": namespace}
    if kind == "Job":
        failed = conditions.get("Failed", {}).get("status") == "True"
        complete = conditions.get("Complete", {}).get("status") == "True"
        state = "Failed" if failed else "Complete" if complete else "Running"
        if spec.get("suspend"):
            state = "Suspended"
        row |= {"state": state, "failed_pods": int(status.get("failed", 0))}
        row["problem"] = "failed_job" if failed else None
        return compact(row | {"reason": _messages(conditions, ("Failed", "True"))})
    if kind == "DaemonSet":
        desired = int(status.get("desiredNumberScheduled", 0))
        ready, available = int(status.get("numberReady", 0)), int(status.get("numberAvailable", 0))
        updated = int(status.get("updatedNumberScheduled", 0))
    else:
        desired = int(spec.get("replicas", 1))
        ready, available = (
            int(status.get("readyReplicas", 0)),
            int(status.get("availableReplicas", 0)),
        )
        updated = int(status.get("updatedReplicas", 0))
    stuck = _messages(
        conditions, ("Progressing", "False"), ("ReplicaFailure", "True"), ("Available", "False")
    )
    problem = None
    if available < desired:
        problem = "short_of_replicas"
    elif stuck:
        problem = "stuck_rollout"
    row |= {
        "desired": desired,
        "ready": ready,
        "available": available,
        "updated": updated,
        "problem": problem,
        "update_in_progress": True if updated < desired and not stuck else None,
        "reason": stuck,
    }
    return compact(row)


@dataclass
class PodResources:
    """Effective per-pod totals, as the scheduler computes them."""

    request: dict[str, Decimal | None]
    limit: dict[str, Decimal | None]  # None: at least one container has no limit
    without_request: dict[str, list[str]]


def pod_resources(spec: Json) -> PodResources:
    containers = dicts(spec.get("containers"))
    inits = dicts(spec.get("initContainers"))
    sidecars = [c for c in inits if c.get("restartPolicy") == "Always"]
    one_shot = [c for c in inits if c.get("restartPolicy") != "Always"]
    running = containers + sidecars
    result = PodResources({}, {}, {})

    def amount(container: Json, side: str, resource: str) -> Decimal | None:
        resources = sub(container, "resources")
        value = parse(sub(resources, side).get(resource))
        if value is None and side == "requests":  # Kubernetes defaults a request to the limit
            return parse(sub(resources, "limits").get(resource))
        return value

    for resource in ("cpu", "memory"):
        requests = [amount(c, "requests", resource) for c in running]
        known = [r for r in requests if r is not None]
        init = [r for c in one_shot if (r := amount(c, "requests", resource)) is not None]
        result.request[resource] = max([sum(known, Decimal(0)), *init]) if known or init else None
        limits = [amount(c, "limits", resource) for c in running]
        bounded = [x for x in limits if x is not None]
        result.limit[resource] = (
            sum(bounded, Decimal(0)) if bounded and len(bounded) == len(limits) else None
        )
        result.without_request[resource] = [
            str(c["name"]) for c, r in zip(running, requests, strict=True) if r is None
        ]
    return result


def pod_usage(metric: Json) -> dict[str, Decimal]:
    totals = {"cpu": Decimal(0), "memory": Decimal(0)}
    for container in dicts(metric.get("containers")):
        for resource in totals:
            totals[resource] += parse(sub(container, "usage").get(resource)) or Decimal(0)
    return totals


def service_rows(services: Iterable[Json], slices: Iterable[Json]) -> list[Json]:
    ready: dict[tuple[str, str], set[str]] = {}
    not_ready: dict[tuple[str, str], set[str]] = {}
    for item in slices:
        service = sub(meta(item), "labels").get("kubernetes.io/service-name")
        where = (str(meta(item).get("namespace")), str(service))
        for endpoint in dicts(item.get("endpoints")):
            address = ",".join(cast(list[str], endpoint.get("addresses") or []))
            target = str(sub(endpoint, "targetRef").get("name") or address)
            # An absent `ready` means ready, by the EndpointSlice API's own definition.
            up = sub(endpoint, "conditions").get("ready") is not False
            (ready if up else not_ready).setdefault(where, set()).add(target)
    rows: list[Json] = []
    for service in services:
        namespace, name = key(service)
        spec = sub(service, "spec")
        kind = str(spec.get("type", "ClusterIP"))
        up, down = ready.get((namespace, name), set()), not_ready.get((namespace, name), set())
        rows.append(
            compact(
                {
                    "name": name,
                    "namespace": namespace,
                    "type": kind,
                    "ports": ", ".join(
                        f"{p.get('port')}/{p.get('protocol', 'TCP')}"
                        for p in dicts(spec.get("ports"))
                    ),
                    "selector": spec.get("selector"),
                    "ready_endpoints": None if kind == "ExternalName" else len(up),
                    "not_ready_endpoints": None if kind == "ExternalName" else len(down - up),
                    "external_name": spec.get("externalName"),
                }
            )
        )
    return rows


def secret_row(secret: Json) -> Json:
    """The only view of a Secret that leaves this process. Built up from named fields, because
    values also hide in annotations (kubectl's last-applied copy)."""
    about = meta(secret)
    return {
        "namespace": about.get("namespace"),
        "name": about.get("name"),
        "type": secret.get("type"),
        "keys": sorted({*sub(secret, "data"), *sub(secret, "stringData")}),
        "created": about.get("creationTimestamp"),
    }


def event_rows(events: Iterable[Json]) -> list[Json]:
    """Events merged by object and reason, newest first."""
    merged: dict[tuple[str, ...], Json] = {}
    for event in events:
        target = sub(event, "involvedObject")
        series = sub(event, "series")
        last = (
            series.get("lastObservedTime")
            or event.get("lastTimestamp")
            or event.get("eventTime")
            or meta(event).get("creationTimestamp")
        )
        row: Json = {
            "namespace": meta(event).get("namespace"),
            "object": f"{target.get('kind')}/{target.get('name')}",
            "type": event.get("type"),
            "reason": event.get("reason"),
            "message": text(str(event.get("message") or ""))[:300],
            "times_reported": int(series.get("count") or event.get("count") or 1),
            "last_seen": str(last or ""),
        }
        where = tuple(str(row[k]) for k in ("namespace", "object", "type", "reason"))
        if earlier := merged.get(where):
            newest = max(earlier, row, key=lambda r: str(r["last_seen"]))
            row = {**newest, "times_reported": earlier["times_reported"] + row["times_reported"]}
        merged[where] = row
    return sorted(merged.values(), key=lambda r: str(r["last_seen"]), reverse=True)

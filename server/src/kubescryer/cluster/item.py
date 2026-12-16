"""One pod, workload or node in the parts an InfoPanel shows.

Whether something is wrong is decided here. The model picks and orders the parts, and copies them.
"""

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Literal

from kubescryer.cluster import views
from kubescryer.cluster.client import Json, sub
from kubescryer.cluster.quantity import format_cpu, format_memory
from kubescryer.cluster.redact import text

type Health = Literal["ok", "warn", "bad", "done", "unknown"]

MAX_LABELS = 40
MAX_NAMES = 3
_FAILING = re.compile(
    r"crashloop|error|fail|backoff|oomkilled|evicted|errimage|invalidimage|createcontainer", re.I
)
# Conditions that mean trouble when they are True name the trouble; the others name what is good.
_GOOD = re.compile(
    r"(?:Ready|Healthy|Available|Progressing|Scheduled|Initialized|Complete|CriteriaMet)$"
)
_NEUTRAL = {"Suspended", "PodReadyToStartContainers"}
_CONDITION_NAMES = {
    "ContainersReady": "Containers ready",
    "PodScheduled": "Scheduled",
    "MemoryPressure": "Memory",
    "DiskPressure": "Disk",
    "PIDPressure": "Process IDs",
    "NetworkUnavailable": "Network",
}


def pod_health(row: Json) -> Health:
    """From a `views.pod_row`."""
    status = str(row["status"])
    if status in {"Succeeded", "Completed"}:
        return "done"
    if row["ready"]:
        return "ok"
    return "bad" if _FAILING.search(status) else "warn"


def conditions(item: Json) -> list[Json]:
    """Each condition with `ok` saying whether it is as it should be, null when nobody knows."""
    rows: list[Json] = []
    for condition in views.dicts(sub(item, "status").get("conditions")):
        kind, state = str(condition["type"]), condition.get("status")
        if kind in _NEUTRAL:
            continue
        short = kind.rpartition("/")[2]
        ok = None if state not in {"True", "False"} else (state == "True") == is_good(kind)
        name = _CONDITION_NAMES.get(short, short)
        if ok and not is_good(kind) and short not in _CONDITION_NAMES:
            name = f"No {short}"
        row: Json = {"name": name, "ok": ok}
        if not ok:
            why = ": ".join(str(v) for k in ("reason", "message") if (v := condition.get(k)))
            row["reason"] = text(why)[:300]
        rows.append(row)
    return rows


def is_good(condition: str) -> bool:
    """Whether a condition of this type is healthy when it is True."""
    return bool(_GOOD.search(condition))


def labels(item: Json) -> list[str]:
    """As key=value: own keys, then Kubernetes' and others' domains, then deprecated copies."""
    found = sub(views.meta(item), "labels")
    keys = sorted(found, key=_label_order)
    return [text(f"{k}={found[k]}") for k in keys][:MAX_LABELS]


def _label_order(key: str) -> tuple[bool, bool, bool]:
    domain = key.rpartition("/")[0]
    return "beta.kubernetes.io" in domain, bool(domain), not domain.endswith("kubernetes.io")


def moment(stamp: object) -> str | None:
    if not stamp:
        return None
    return datetime.fromisoformat(str(stamp)).strftime("%Y-%m-%d %H:%M UTC")


def images(spec: Json) -> str:
    """Without registry and digest, which are long and rarely what is asked about."""
    names = [str(c.get("image", "")) for c in views.dicts(spec.get("containers"))]
    return listed([n.rpartition("/")[2].partition("@")[0] for n in names])


def listed(names: Sequence[str]) -> str:
    unique = list(dict.fromkeys(names))
    more = len(unique) - MAX_NAMES
    return ", ".join(unique[:MAX_NAMES]) + (f" and {more} more" if more > 0 else "")


def facts(**values: object) -> list[Json]:
    """`pod_ip="10.0.0.1"` becomes a row called "Pod IP". Absent values are left out."""
    return [
        {"name": k.replace("_", " ").capitalize().replace(" ip", " IP"), "value": str(v)}
        for k, v in values.items()
        if v not in {None, ""}
    ]


def usage_stats(
    used: dict[str, Decimal] | None, needs: views.PodResources, *, each: bool = False
) -> list[Json]:
    """CPU and memory of one pod, or the average of several. Usage null means not measured."""
    stats: list[Json] = []
    for resource, title, show in (("cpu", "CPU", format_cpu), ("memory", "Memory", format_memory)):
        amounts = views.compact(
            {"request": show(needs.request[resource]), "limit": show(needs.limit[resource])}
        )
        usage = show(used[resource]) if used else None
        name = f"{title} per pod" if each else title
        stats.append({"title": name, "resource": resource, "usage": usage, **amounts})
    return stats


def restart_stat(pod: Json) -> Json:
    """How often the containers restarted, and how the last one ended."""
    statuses = views.dicts(sub(pod, "status").get("containerStatuses"))
    ended = [last for s in statuses if (last := sub(sub(s, "lastState"), "terminated"))]
    notes: list[str] = []
    if ended:
        last = max(ended, key=lambda e: str(e.get("finishedAt")))
        notes = [f"last exit {last.get('exitCode')} ({last.get('reason')})"]
        if when := moment(last.get("finishedAt")):
            notes.append(when)
    count = sum(int(s.get("restartCount", 0)) for s in statuses)
    return {"title": "Restarts", "value": str(count), **({"notes": notes} if notes else {})}


def workload_state(row: Json) -> tuple[str, Health]:
    """The words and colour for a `views.workload_row`."""
    if row["kind"] == "Job":
        healths: dict[str, Health] = {"Failed": "bad", "Complete": "done", "Running": "ok"}
        return str(row["state"]), healths.get(str(row["state"]), "unknown")
    if row.get("problem") == "short_of_replicas":
        return "Short of replicas", "warn" if row["available"] else "bad"
    if row.get("problem") == "stuck_rollout":
        return "Stuck rollout", "warn"
    if not row["desired"]:
        return "Scaled to zero", "unknown"
    return ("Updating", "warn") if row.get("update_in_progress") else ("Healthy", "ok")


def selecting(services: Iterable[Json], namespace: str, pod_labels: Json) -> list[str]:
    """Services whose selector matches these labels."""
    names: list[str] = []
    for service in services:
        where, name = views.key(service)
        selector = sub(sub(service, "spec"), "selector")
        matches = all(pod_labels.get(k) == v for k, v in selector.items())
        if where == namespace and selector and matches:
            names.append(name)
    return names


def routing(ingresses: Iterable[Json], namespace: str, services: Sequence[str]) -> list[str]:
    """Ingresses that send traffic to one of these services."""
    names: list[str] = []
    for ingress in ingresses:
        where, name = views.key(ingress)
        spec = sub(ingress, "spec")
        paths = [
            p
            for r in views.dicts(spec.get("rules"))
            for p in views.dicts(sub(r, "http").get("paths"))
        ]
        backends = [sub(p, "backend") for p in paths] + [sub(spec, "defaultBackend")]
        targets = {sub(b, "service").get("name") for b in backends}
        if where == namespace and targets & set(services):
            names.append(name)
    return names


def autoscaler(scalers: Iterable[Json], namespace: str, kind: str, name: str) -> str | None:
    """The limits of the autoscaler that resizes this workload."""
    for scaler in scalers:
        spec = sub(scaler, "spec")
        target = sub(spec, "scaleTargetRef")
        if views.key(scaler)[0] == namespace and (target.get("kind"), target.get("name")) == (
            kind,
            name,
        ):
            return f"{spec.get('minReplicas', 1)} to {spec.get('maxReplicas')} replicas"
    return None


def pod_counts(rows: Sequence[Json]) -> Json:
    """How many pods are in which state, and which ones are in trouble."""
    healths = [pod_health(r) for r in rows]
    troubled = sorted(
        (r for r in rows if pod_health(r) in {"bad", "warn"}), key=lambda r: pod_health(r) == "warn"
    )
    keys = ("name", "namespace", "status", "ready", "reason")
    return {
        "failing": healths.count("bad"),
        "not_ready": healths.count("warn"),
        "ready": healths.count("ok"),
        "completed": healths.count("done"),
        "problems": [{k: r[k] for k in keys if k in r} for r in troubled[:20]],
    }

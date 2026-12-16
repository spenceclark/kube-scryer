"""The right answers, from kubectl as an administrator, and checks of what an answer draws.

Shares no code with the app's tools. An answer is a list of records: the cells of one table row,
pod tile or chart bar, after the titles of the tabs or sections it sits in.
"""

import json
import re
import subprocess
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

type Json = dict[str, Any]
type Records = list[list[str]]
type Check = Callable[[Records], list[str]]

LOCAL = Path(__file__).resolve().parents[1] / ".local"
OURS = ["shop", "payments", "data", "ops"]
UNITS = {"n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9}
UNITS |= {"Ki": 2.0**10, "Mi": 2.0**20, "Gi": 2.0**30}
NUMBER = re.compile(r"(?<![\w.-])(\d[\d,]*\.?\d*)\s*(Ki|Mi|Gi|[numkMG])?(?:B|iB)?(?![\w.-])")


def kubectl(resource: str) -> list[Json]:
    admin = str(LOCAL / "admin.kubeconfig")
    command = ["kubectl", "--kubeconfig", admin, "--context", "kind-kubescryer-spike6"]
    done = subprocess.run(
        [*command, "get", resource, "-A", "-o", "json"],
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(done.stdout)["items"]


def quantity(value: str) -> float:
    match = re.fullmatch(r"([\d.]+)(\D*)", value)
    assert match, value
    return float(match[1]) * UNITS[match[2]]


def where(item: Json) -> tuple[str, str]:
    return item["metadata"]["namespace"], item["metadata"]["name"]


def has(record: list[str], word: str) -> bool:
    """As a whole name: `web` is not in `web-tls`, but it is in `shop/web` and `web (shop)`."""
    return re.search(rf"(?<![\w.-]){re.escape(word)}(?![\w.-]*\w)", " | ".join(record)) is not None


def numbers(record: list[str]) -> list[float]:
    """Every number in a record, in base units and as written."""
    found: list[float] = []
    for digits, unit in NUMBER.findall(" | ".join(record)):
        plain = float(digits.replace(",", ""))
        found += [plain, plain * UNITS[unit]]
    return found


def near(record: list[str], *values: float) -> bool:
    """One of the values, allowing for rounding in what is drawn."""
    return any(abs(n - v) <= max(abs(v) * 0.01, 1e-9) for n in numbers(record) for v in values)


def need(records: Records, what: str, fits: Callable[[list[str]], bool]) -> list[str]:
    return [] if any(fits(r) for r in records) else [f"missing: {what}"]


def deployments() -> dict[str, tuple[int, int]]:
    return {
        d["metadata"]["name"]: (d["spec"]["replicas"], d["status"].get("availableReplicas", 0))
        for d in kubectl("deployments")
    }


def unavailable() -> Check:
    all_of_them = deployments()
    short = {n: v for n, v in all_of_them.items() if v[1] < v[0]}

    def check(records: Records) -> list[str]:
        problems: list[str] = []
        for name, (desired, available) in short.items():
            what = f"{name} with {available} of {desired}"
            problems += need(
                records,
                what,
                lambda r, n=name, d=desired, a=available: has(r, n) and near(r, d) and near(r, a),
            )
        wrong = [n for n in all_of_them.keys() - short if any(r and has(r, n) for r in records)]
        return problems + [f"also lists {n}" for n in sorted(wrong)]

    return check


def images() -> Check:
    wanted = {
        (p["metadata"]["namespace"], *c["image"].rsplit("/", 1)[-1].split(":"))
        for p in kubectl("pods")
        for c in p["spec"]["containers"]
        if p["metadata"]["namespace"] in OURS
    }

    def check(records: Records) -> list[str]:
        return [
            p
            for ns, image, tag in sorted(wanted)
            for p in need(
                records,
                f"{image}:{tag} in {ns}",
                lambda r, w=(ns, image, tag): all(x in " | ".join(r) for x in w),
            )
        ]

    return check


def restarts() -> Check:
    counts = {
        (p["metadata"]["name"], s["name"]): s["restartCount"]
        for p in kubectl("pods")
        for s in p["status"].get("containerStatuses", [])
        if s["restartCount"]
    }

    def check(records: Records) -> list[str]:
        problems: list[str] = []
        for (pod, name), count in counts.items():
            app = pod.rsplit("-", 2)[0]
            problems += need(
                records,
                f"container {name} of {app} with {count} restarts",
                lambda r, a=app, n=name, c=count: a in " | ".join(r) and has(r, n) and str(c) in r,
            )
        return problems

    return check


def totals() -> Check:
    wanted: dict[str, dict[str, float]] = defaultdict(lambda: {"cpu": 0.0, "memory": 0.0})
    for pod in kubectl("pods"):
        if pod["metadata"]["namespace"] in OURS:
            for c in pod["spec"]["containers"]:
                for name, value in c["resources"].get("requests", {}).items():
                    wanted[pod["metadata"]["namespace"]][name] += quantity(value)

    def check(records: Records) -> list[str]:
        problems: list[str] = []
        for ns, sums in wanted.items():
            cpu, memory = sums["cpu"], sums["memory"]
            problems += need(
                records,
                f"{ns} cpu {cpu:.3f}",
                lambda r, n=ns, v=cpu: has(r, n) and near(r, v, v * 1000),
            )
            options = [memory, memory / 2**20, memory / 2**30, memory / 1e6]
            problems += need(
                records,
                f"{ns} memory {memory / 2**20:.1f}Mi",
                lambda r, n=ns, v=options: has(r, n) and near(r, *v),
            )
        return problems

    return check


def endpoints() -> Check:
    ready = {
        (s["metadata"]["namespace"], s["metadata"]["labels"]["kubernetes.io/service-name"])
        for s in kubectl("endpointslices")
        if any(e["conditions"].get("ready") is not False for e in s.get("endpoints") or [])
    }
    services = [s for s in kubectl("services") if s["spec"]["type"] != "ExternalName"]
    empty = {where(s)[1] for s in services if where(s) not in ready}
    fine = {where(s)[1] for s in services} - empty

    def check(records: Records) -> list[str]:
        problems = [p for n in sorted(empty) for p in need(records, n, lambda r, n=n: has(r, n))]
        wrong = [n for n in fine if any(r and (r[0] == n or r[-1] == n) for r in records)]
        return problems + [f"also lists {n}" for n in sorted(wrong)]

    return check


def certificates() -> Check:
    limit = datetime.now(UTC) + timedelta(days=30)
    soon: dict[str, str] = {}
    later: set[str] = set()
    for c in kubectl("certificates.pki.example.test"):
        if datetime.fromisoformat(c["status"]["notAfter"]) <= limit:
            soon[where(c)[1]] = c["spec"]["issuerRef"]["name"]
        else:
            later.add(where(c)[1])

    def check(records: Records) -> list[str]:
        problems = [
            p
            for name, issuer in soon.items()
            for p in need(
                records,
                f"{name} from {issuer}",
                lambda r, n=name, i=issuer: has(r, n) and i in " | ".join(r),
            )
        ]
        wrong = [n for n in later if any(has(r, n) for r in records)]
        return problems + [f"also lists {n}" for n in sorted(wrong)]

    return check


def drills() -> Check:
    grades = {
        where(p)[1]: p["status"]["restoreDrill"]["grade"]
        for p in kubectl("backupplans.ops.example.test")
    }

    def check(records: Records) -> list[str]:
        return [
            p
            for name, grade in grades.items()
            for p in need(
                records,
                f"{name} graded {grade}",
                lambda r, n=name, g=grade: has(r, n) and has(r, g),
            )
        ]

    return check


def unhealthy() -> Check:
    names = [n for n, (desired, available) in deployments().items() if available < desired]
    specs = {
        d["metadata"]["name"]: d["spec"]["template"]["spec"]["containers"]
        for d in kubectl("deployments")
    }

    def check(records: Records) -> list[str]:
        problems: list[str] = []
        for name in names:
            problems += need(records, name, lambda r, n=name: has(r, n))
            mine = [r for r in records if has(r, name)]
            for c in specs[name]:
                image = c["image"].rsplit("/", 1)[-1]
                problems += need(
                    mine,
                    f"{name} runs {image}",
                    lambda r, i=image: all(x in " | ".join(r) for x in i.split(":")),
                )
            for resource in ("cpu", "memory"):
                each = [
                    quantity(c["resources"]["requests"][resource])
                    for c in specs[name]
                    if resource in c["resources"].get("requests", {})
                ]
                whole = any(near(r, sum(each)) for r in mine)
                parts = all(any(near(r, v) for r in mine) for v in each)
                if each and not (whole or parts):
                    problems.append(f"missing: {name} {resource} request")
        return problems

    return check


def nodes() -> Check:
    names = [n for n, (desired, available) in deployments().items() if available < desired]
    placed = {
        p["metadata"]["name"]: p["spec"].get("nodeName")
        for p in kubectl("pods")
        if p["metadata"]["name"].rsplit("-", 2)[0] in names
    }

    def check(records: Records) -> list[str]:
        problems: list[str] = []
        for pod, node in placed.items():
            mine = [r for r in records if any(pod in cell for cell in r)]
            if node:
                problems += need(mine, f"{pod} on {node}", lambda r, n=node: has(r, n))
            elif any("kubescryer-spike6-" in " | ".join(r) for r in mine):
                problems.append(f"{pod} is on no node, but the answer gives it one")
        return problems

    return check


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    check: Callable[[], Check]
    follows: str | None = None  # asked in the same conversation as this one


QUESTIONS = [
    Question(
        "unavailable",
        "Which deployments have fewer available replicas than desired?",
        unavailable,
    ),
    Question("images", "Show the container images and versions in each namespace.", images),
    Question("restarts", "Rank containers by restart count.", restarts),
    Question(
        "requests",
        "Compare the total CPU and memory requests of all pods in each of the namespaces shop, "
        "payments, data and ops.",
        totals,
    ),
    Question("endpoints", "Which services have no ready endpoints?", endpoints),
    Question(
        "certificates",
        "Show certificates expiring within 30 days, grouped by issuer.",
        certificates,
    ),
    Question(
        "new-field",
        "For each BackupPlan, show the grade of its latest restore drill.",
        drills,
    ),
    Question(
        "sections",
        "Show the unhealthy workloads, then the container images they use, and then their CPU and "
        "memory requests.",
        unhealthy,
    ),
    Question(
        "follow-up",
        "Which nodes are the pods of those workloads on?",
        nodes,
        follows="sections",
    ),
]

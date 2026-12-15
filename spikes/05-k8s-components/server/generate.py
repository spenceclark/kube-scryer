"""Ask Claude fixture questions with the Kubernetes library (and the stock library for comparison),
save each generated OpenUI program, and check its component props against the fixtures.

Usage: uv run python generate.py [k8s|stock|both] [question-id ...]   (see run-generate.ps1)
Writes ../web/public/generated/<library>-<id>.oui and ../evidence/generated-<library>-<id>.json
"""

import asyncio
import json
import re
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import fixtures
from agent_def import MODEL, build_agent

HERE = Path(__file__).parent
OUT = HERE.parent / "web" / "public" / "generated"
EVIDENCE = HERE.parent / "evidence"

QUESTIONS = {
    "pod-health": ("shop", "How healthy are the pods in the shop namespace?"),
    "requests": (
        "shop",
        "What CPU and memory do the shop deployments request and limit,"
        " and how much are they using?",
    ),
    "services": ("shop", "Which services in shop have no ready endpoints?"),
    "platform": ("platform", "Give me an overview of the platform namespace: pods and resources."),
}

# ---------------------------------------------------------------------------------------------
# Minimal OpenUI Lang reading, enough to pull props out of PodGrid / ResourceAllocation calls.

STATEMENT = re.compile(r"^\s*([A-Za-z_]\w*)\s*=\s*(.+)$")
OBJECT = re.compile(r"\{[^{}]*\}")
PAIR = re.compile(r'(\w+)\s*:\s*("(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?|true|false|null)')
CALL = re.compile(r"\b([A-Z]\w*)\(")


def statements(program: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in program.splitlines():
        if m := STATEMENT.match(line):
            out[m.group(1)] = m.group(2)
    return out


def resolve(expr: str, stmts: dict[str, str], depth: int = 0) -> str:
    """Inline bare identifiers that refer to other statements (one or two levels)."""
    if depth > 2:
        return expr
    return re.sub(
        r"(?<![\w\"])([a-z_]\w*)(?![\w\"(:])",
        lambda m: (
            resolve(stmts[m.group(1)], stmts, depth + 1)
            if m.group(1) in stmts and m.group(1) not in {"true", "false", "null"}
            else m.group(0)
        ),
        expr,
    )


def objects(expr: str) -> list[dict[str, Any]]:
    rows = []
    for obj in OBJECT.findall(expr):
        row: dict[str, Any] = {}
        for key, raw in PAIR.findall(obj):
            row[key] = json.loads(raw)
        rows.append(row)
    return rows


def calls_of(program: str, component: str) -> list[str]:
    stmts = statements(program)
    return [resolve(v, stmts) for v in stmts.values() if v.lstrip().startswith(f"{component}(")]


def quantity(raw: Any) -> Decimal | None:
    if raw is None:
        return None
    s = str(raw)
    units = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "m": Decimal("0.001")}
    for suffix, factor in units.items():
        if s.endswith(suffix):
            return Decimal(s[: -len(suffix)]) * Decimal(factor)
    return Decimal(s)


# ---------------------------------------------------------------------------------------------
# Checks against the fixtures.


def check_podgrid(program: str, ns: str) -> list[str]:
    problems: list[str] = []
    grids = calls_of(program, "PodGrid")
    if not grids:
        return ["no PodGrid"]
    shown = {p["name"]: p for g in grids for p in objects(g) if "name" in p}
    want = {p["name"]: p for p in fixtures.PODS[ns]}
    if missing := set(want) - set(shown):
        problems.append(f"missing pods {sorted(missing)}")
    if extra := set(shown) - set(want):
        problems.append(f"invented pods {sorted(extra)}")
    for name, p in shown.items():
        w = want.get(name)
        if not w:
            continue
        for key in ("status", "ready", "restarts"):
            if key in p and p[key] != w[key]:
                problems.append(f"{name}.{key}={p[key]!r} want {w[key]!r}")
    return problems


def check_allocation(program: str, ns: str) -> list[str]:
    problems: list[str] = []
    allocs = calls_of(program, "ResourceAllocation")
    if not allocs:
        return ["no ResourceAllocation"]
    want = {w["name"]: w for w in fixtures.WORKLOADS[ns]}
    kinds_seen = set()
    for call in allocs:
        kind = "memory" if re.match(r'ResourceAllocation\(\s*"memory"', call) else "cpu"
        kinds_seen.add(kind)
        for row in objects(call):
            w = want.get(row.get("name", ""))
            if not w:
                problems.append(f"{kind}: unknown workload {row.get('name')!r}")
                continue
            for key in ("request", "limit"):
                got = row.get(key)
                exp = w[f"{kind}_{key}"]
                if (got is None) != (exp is None) or (
                    got is not None and quantity(got) != quantity(exp)
                ):
                    problems.append(f"{kind} {w['name']}.{key}={got!r} want {exp!r}")
            name = w["name"]
            if row.get("usage") is not None:
                problems.append(f"{kind} {name}.usage={row['usage']!r} (metrics unavailable)")
            if "replicas" in row and row["replicas"] != w["replicas"]:
                problems.append(f"{kind} {name}.replicas={row['replicas']} want {w['replicas']}")
    if kinds_seen != {"cpu", "memory"}:
        problems.append(f"resources shown: {sorted(kinds_seen)}")
    return problems


def evaluate(qid: str, library: str, program: str) -> dict[str, Any]:
    ns = QUESTIONS[qid][0]
    components = sorted(set(CALL.findall(program)))
    result: dict[str, Any] = {"components": components}
    if library == "k8s":
        expected = {
            "pod-health": ["PodGrid"],
            "requests": ["ResourceAllocation"],
            "services": [],
            "platform": ["PodGrid", "ResourceAllocation"],
        }[qid]
        result["expected_custom"] = expected
        result["selected_ok"] = all(c in components for c in expected) and (
            qid != "services" or not {"PodGrid", "ResourceAllocation"} & set(components)
        )
        problems: list[str] = []
        if "PodGrid" in components or "PodGrid" in expected:
            problems += check_podgrid(program, ns)
        if "ResourceAllocation" in components or "ResourceAllocation" in expected:
            problems += check_allocation(program, ns)
        result["fixture_problems"] = problems
    return result


def clean(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```\w*\n|\n```$", "", text)
    return text


async def run(library: str, qid: str) -> None:
    agent = build_agent(library)
    _, question = QUESTIONS[qid]
    t0 = time.perf_counter()
    result = await agent.run(question)
    seconds = time.perf_counter() - t0
    program = clean(result.output)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{library}-{qid}.oui").write_text(program, encoding="utf-8")
    usage = result.usage
    record = {
        "library": library,
        "id": qid,
        "model": MODEL,
        "question": question,
        "seconds": round(seconds, 1),
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "program_bytes": len(program.encode()),
        **evaluate(qid, library, program),
    }
    (EVIDENCE / f"generated-{library}-{qid}.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8"
    )
    print(json.dumps(record))


async def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    libraries = ["k8s", "stock"] if which == "both" else [which]
    ids = sys.argv[2:] or list(QUESTIONS)
    for library in libraries:
        for qid in ids:
            await run(library, qid)


if __name__ == "__main__":
    asyncio.run(main())

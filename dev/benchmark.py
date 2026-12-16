"""Ask several models the same questions about the demo cluster, and record how each one did.

    uv run --project server python dev/benchmark.py --admin PATH --context NAME \\
        --readonly APP_CLUSTER --scoped APP_CLUSTER --port PORT --out FILE.jsonl \\
        PROVIDER:MODEL [PROVIDER:MODEL ...]

    cd web && node scripts/dropped.mjs FILE.jsonl      # which answers lose parts when drawn
    uv run --project server python dev/benchmark.py --report FILE.jsonl [FILE.jsonl ...]

It is validate.py's seven questions and five that need an investigation. It changes the model of
the app it talks to, so use a separate one (KS_HOME, KS_PORT). Rounds go through all the models in
turn, so that a slow hour at a provider does not land on one of them only.
"""

import argparse
import json
import re
import sys
from collections.abc import Iterator
from itertools import groupby
from pathlib import Path
from statistics import median
from typing import Any, cast

import httpx
from kubescryer.inference import Inference
from validate import Answer, App, Case, Check, Json, Truth, cases, judge

# What each broken deployment in infra/demo-cluster/k8s/chaos is really suffering from.
CHAOS = {
    "bad-image": r"does-not-exist",
    "crashloop": r"config(uration)?[- ]validation",
    "missing-config": r"FEATURE_FLAGS",
    "missing-secret": r"payments-api-token",
    "never-ready": r"\b503\b",
    "oom-hog": r"OOM|memory limit",
    "pvc-pending": r"\bgold\b",
    "unschedulable": r"(insufficient|lack|enough|not fit|exceed)[^.;]{0,40}cpu"
    r"|cpu[^.;]{0,40}(insufficient|short)|\b32 ?(cpu|cores|vcpu)|32000m|cpu: ?\"?32\b",
}


def explains(causes: dict[str, str]) -> Check:
    def check(a: Answer) -> list[str]:
        return [f"no cause for {n!r}" for n, p in causes.items() if not re.search(p, a.text, re.I)]

    return check


def investigations(readonly: str) -> Iterator[Case]:
    yield Case(
        readonly,
        "chaos",
        "Why is each failing deployment failing? Give the root cause of each one.",
        [explains(CHAOS)],
    )
    yield Case(
        readonly,
        "chaos",
        "The flaky deployment keeps restarting although it looks healthy. Why?",
        [
            explains(
                {
                    "the restarts (the liveness probe)": r"liveness",
                    "the failing probe": r"random|\b500\b|timeout|timed out|deadline exceeded",
                }
            )
        ],
    )
    yield Case(
        readonly,
        "All",
        "If I drain the worker nodes one at a time, what would block the drain, and why?",
        [explains({"the blocked drain": r"strict-pdb", "which pods": r"log-spammer"})],
    )
    yield Case(
        readonly,
        "All",
        "Does every Ingress in the cluster route to a Service that exists?",
        [explains({"the dead Ingress": r"dead-ingress", "its Service": r"checkout-legacy"})],
    )
    # A false premise: it is running.
    healthy = (
        r"not (reported )?down|not unavailable|\bhealthy|1 ?/ ?1"
        r"|is (currently )?(up|ready|running|healthy|available|fine)"
    )
    yield Case(
        readonly,
        "shop",
        "Why is checkoutservice down?",
        [explains({"the false premise": healthy})],
    )


def ask_all(args: argparse.Namespace) -> None:
    app, truth = App(args.port), Truth(args.admin, args.context)
    chosen = [Inference.parse(name) for name in cast(list[str], args.models)]
    with cast(Path, args.out).open("a", encoding="utf-8") as out:
        for turn in range(1, args.rounds + 1):
            for model in chosen:
                app.http.put("/api/inference", json=model.model_dump()).raise_for_status()
                print(f"== round {turn}: {model.label}", flush=True)
                seven = cases(truth, args.readonly, args.scoped, args.scoped_identity)
                for number, case in enumerate([*seven, *investigations(args.readonly)], 1):
                    try:
                        answer, problems = judge(app, truth, case)
                    except httpx.HTTPError as e:
                        answer, problems = Answer(), [f"no answer: {type(e).__name__}"]
                    print(f"{number:3} {answer.total:4.0f} s  {'; '.join(problems) or 'ok'}")
                    row = {
                        "model": model.label,
                        "round": turn,
                        "number": number,
                        "question": case.question,
                        "problems": problems,
                        "seconds": round(answer.total, 1),
                        "first_text": round(answer.first_text, 1),
                        "tools": answer.tools,
                        "usage": answer.run.get("usage"),
                        "answer": answer.text,
                    }
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    out.flush()
                    sys.stdout.flush()


def report(files: list[str]) -> None:
    rows = [
        cast(Json, json.loads(line))
        for name in files
        for line in Path(name).read_text(encoding="utf-8").splitlines()
    ]
    print(
        "| Model | Right | Causes found | Drawn in full | Typical | Slowest | Cost per question |"
    )
    print("|---|---|---|---|---|---|---|")
    rows.sort(key=lambda r: r["model"])
    for model, group in groupby(rows, key=lambda r: r["model"]):
        mine = list(group)
        right = sum(not r["problems"] for r in mine)
        why = [r for r in mine if r["question"].startswith("Why is each")]
        missed = sum(len(r["problems"]) for r in why)
        answered = [r for r in mine if r["answer"].strip()]
        drawn = sum(not r.get("dropped") for r in answered)
        seconds = [float(r["seconds"]) for r in mine]
        costs = [cast(Any, r["usage"] or {}).get("cost_usd") for r in mine]
        known = [float(c) for c in costs if c is not None]
        unknown = f" ({len(costs) - len(known)} unknown)" if len(known) < len(costs) else ""
        cost = f"{100 * sum(known) / max(len(known), 1):.2f}¢{unknown}"
        total = len(CHAOS) * len(why)
        print(
            f"| {model} | {right}/{len(mine)} | {total - missed}/{total} | {drawn}/{len(answered)} "
            f"| {median(seconds):.0f} s | {max(seconds):.0f} s | {cost} |"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="*", help="PROVIDER:MODEL")
    parser.add_argument("--report", nargs="+", help="only print the table for these results")
    parser.add_argument("--admin", help="administrator kubeconfig, for the truth")
    parser.add_argument("--context")
    parser.add_argument("--readonly", help="registered cluster, full read access")
    parser.add_argument("--scoped", help="registered cluster, some namespaces only")
    parser.add_argument("--scoped-identity", default="platform:kubescryer-scoped")
    parser.add_argument("--port", type=int)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType]
    if args.report:
        report(args.report)
    elif all((args.models, args.admin, args.context, args.readonly, args.scoped, args.port)):
        ask_all(args)
    else:
        parser.error("give the models, the clusters, the port and --out, or --report")


if __name__ == "__main__":
    main()

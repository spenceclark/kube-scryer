"""Paired comparison of two arms, question by question, from a results file.

    python spikes/06-field-selection/eval/compare.py FILE [--arms off on]

Prints JSON. Each figure is the median over repetitions, then the change from the first arm to the
second. An answer that drew nothing counts as infinitely late for `first_visual`, shown as null.
"""

import argparse
import json
import math
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

type Json = dict[str, Any]


def first_visual(run: Json) -> float:
    return math.inf if run["first_visual"] is None else run["first_visual"]


FIGURES: dict[str, Callable[[Json], float]] = {
    "input_tokens": lambda r: r["usage"]["input_tokens"],
    "tool_result_bytes": lambda r: r["tool_result_bytes"],
    "sent_cluster_bytes": lambda r: r["sent_cluster_bytes"],
    "first_visual": first_visual,
    "seconds": lambda r: r["seconds"],
    "cost_usd": lambda r: r["usage"]["cost_usd"],
    "tool_calls": lambda r: len(r["calls"]),
}


def finite(value: float) -> float | None:
    return round(value, 4) if math.isfinite(value) else None


def change(before: float, after: float) -> float | None:
    """-0.25 is a quarter less."""
    if not before or not math.isfinite(before) or not math.isfinite(after):
        return None
    return round(after / before - 1, 2)


def p95(values: list[float]) -> float:
    """The nearest rank, so it is always one of the measured values."""
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def is_cold(run: Json) -> bool:
    return any(not read["cached"] for read in run["schema_reads"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--arms", nargs=2, default=["off", "on"])
    args = parser.parse_args()
    runs: list[Json] = json.loads(args.file.read_text(encoding="utf-8"))["runs"]
    arms: list[list[Json]] = [[r for r in runs if r["arm"] == arm] for arm in args.arms]
    questions = list(dict.fromkeys(r["question"] for r in runs))
    report: Json = {"arms": args.arms, "figures": {}}
    for name, figure in FIGURES.items():
        rows: Json = {}
        changes: list[float] = []
        for question in questions:
            before, after = (
                statistics.median([figure(r) for r in arm if r["question"] == question])
                for arm in arms
            )
            delta = change(before, after)
            rows[question] = [finite(before), finite(after), delta]
            changes += [] if delta is None else [delta]
        overall = [statistics.median([figure(r) for r in arm]) for arm in arms]
        report["figures"][name] = {
            "all_runs": [*(finite(v) for v in overall), change(*overall)],
            "median_of_question_changes": statistics.median(changes),
            "p95": [finite(p95([figure(r) for r in arm])) for arm in arms],
            "by_question": rows,
        }
    for arm, mine in zip(args.arms, arms, strict=True):
        read = [p for r in mine for p in r["projections"]]
        cold = [first_visual(r) for r in mine if is_cold(r)]
        warm = [first_visual(r) for r in mine if not is_cold(r)]
        report[arm] = {
            "runs": len(mine),
            "correct": sum(not r["problems"] for r in mine),
            "correct_as_written": sum(
                not r.get("problems_as_written", r["problems"]) for r in mine
            ),
            "nothing_drawn": sum(r["first_visual"] is None for r in mine),
            "runs_that_sent_a_canary": sum(bool(r["canaries_sent"]) for r in mine),
            "failed_calls": sum(c.get("failed", False) for r in mine for c in r["calls"]),
            "cost_usd": round(sum(r["usage"]["cost_usd"] for r in mine), 2),
            "field_requests": len(read),
            "bytes_read_from_kubernetes": sum(p["raw_bytes"] for p in read),
            "bytes_sent_after_selection": sum(p["sent_bytes"] for p in read),
            "median_reduction": round(
                statistics.median([1 - p["sent_bytes"] / p["raw_bytes"] for p in read]), 3
            )
            if read
            else None,
            "first_visual_with_a_schema_download": [finite(statistics.median(cold)), len(cold)]
            if cold
            else None,
            "first_visual_without": [finite(statistics.median(warm)), len(warm)] if warm else None,
        }
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()

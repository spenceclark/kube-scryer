"""Judge stored answers a second time, as written: the same checks, without drawing defects.

    uv run --project server python spikes/06-field-selection/eval/rejudge.py FILE [--out FILE]

Added after the full run, when the failed answers turned out to hold the right values in programs
the app draws wrongly. Two repairs, the same for every arm: text before a program is dropped, and
`root2 =` starts a program of its own. Nothing else is repaired. `problems` keeps the verdict on
what the user saw; `problems_as_written` is the new one. Needs the cluster, in the state it was in
for the run, and refuses to continue if the first verdict no longer comes out the same.
"""

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from oracle import QUESTIONS
from run import HERE

type Json = dict[str, Any]

PROGRAM = re.compile(r"^root\w*[ \t]*=", re.MULTILINE)


def programs(segment: str) -> list[str]:
    starts = [m.start() for m in PROGRAM.finditer(segment)]
    parts = [segment[a:b] for a, b in zip(starts, [*starts[1:], None], strict=False)]
    return [PROGRAM.sub("root =", part, count=1) for part in parts]


def drawn(answers: list[list[str]]) -> list[Json]:
    runs = [{"segments": [[[0, text]] for text in answer]} for answer in answers]
    done = subprocess.run(
        ["node", str(HERE / "render.mjs")],
        input=json.dumps(runs),
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(done.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data: Json = json.loads(args.file.read_text(encoding="utf-8"))
    runs: list[Json] = data["runs"]
    checks = {q.id: q.check() for q in QUESTIONS}
    segments = [r["answer"].split("\n---\n") for r in runs]
    as_drawn = drawn(segments)
    as_written = drawn([[p for s in answer for p in programs(s)] for answer in segments])
    for run, before, after in zip(runs, as_drawn, as_written, strict=True):
        check = checks[run["question"]]
        first = [p for p in run["problems"] if not re.search(r"^run ended|invalid parts", p)]
        if check(before["records"]) != first:
            raise SystemExit(
                f"The cluster has changed: {run['rep']} {run['arm']} {run['question']}"
            )
        run["problems_as_written"] = check(after["records"])
        if after["invalid"]:
            run["problems_as_written"].append(f"{after['invalid']} invalid parts in the program")
        if run["problems"]:
            print(run["rep"], run["arm"], run["question"], "->", run["problems_as_written"][:4])
    for arm, figures in data["summary"].items():
        for name, group in figures.items():
            mine = [r for r in runs if r["arm"] == arm and name in ("all", r["question"])]
            group["correct_as_written"] = sum(not r["problems_as_written"] for r in mine)
        print(arm, figures["all"]["correct"], "->", figures["all"]["correct_as_written"])
    text = json.dumps(data, indent=1, ensure_ascii=False)
    (args.out or args.file).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()

"""Send the three-part question N times to a running spike-2 server and summarise the timing.

Usage: uv run python probe.py [runs] [base_url]
"""

import json
import sys
import time
import uuid

import httpx

QUESTION = (
    "Show unhealthy deployments, compare CPU requests across namespaces and identify "
    "services with no ready endpoints."
)


def probe(base_url: str) -> dict[str, object]:
    run_id = f"probe-{uuid.uuid4().hex[:8]}"
    body = {
        "threadId": run_id,
        "runId": run_id,
        "tools": [],
        "context": [],
        "messages": [{"id": "u1", "role": "user", "content": QUESTION}],
    }
    start = time.monotonic()
    tools: list[tuple[str, int]] = []
    results: list[int] = []
    sections: list[tuple[int, int]] = []  # (start ms, end ms) of non-empty text segments
    seg_start: int | None = None
    seg_chars = 0
    outcome = "no terminal event"
    with httpx.stream("POST", f"{base_url}/api/chat", json=body, timeout=120) as response:
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            event = json.loads(line[6:])
            ms = round((time.monotonic() - start) * 1000)
            match event["type"]:
                case "TOOL_CALL_START":
                    tools.append((event["toolCallName"], ms))
                case "TOOL_CALL_RESULT":
                    results.append(ms)
                case "TEXT_MESSAGE_START":
                    seg_start, seg_chars = ms, 0
                case "TEXT_MESSAGE_CONTENT":
                    seg_chars += len(event["delta"])
                case "TEXT_MESSAGE_END" if seg_start is not None and seg_chars > 0:
                    sections.append((seg_start, ms))
                case "RUN_FINISHED":
                    outcome = f"finished {ms} ms"
                case "RUN_ERROR":
                    outcome = f"error {ms} ms: {event.get('message')}"
                case _:
                    pass
    return {
        "tools": [f"{name}@{ms}" for name, ms in tools],
        "last_tool_result_ms": max(results, default=None),
        "sections": len(sections),
        "first_section_done_ms": sections[0][1] if sections else None,
        "outcome": outcome,
    }


def main() -> None:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    base_url = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8002"
    for _ in range(runs):
        print(json.dumps(probe(base_url)), flush=True)


if __name__ == "__main__":
    main()

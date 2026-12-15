"""Isolate Pydantic AI: stream the post-tool turn straight from the Anthropic SDK and time it.

Usage: uv run python raw_anthropic_timing.py MODEL
"""

import json
import sys
import time

import anthropic
import app

QUESTION = "Which deployments in shop have fewer available replicas than desired?"
ROWS = [d.model_dump() for d in app.FIXTURE if d.namespace == "shop"]


def main(model: str) -> None:
    client = anthropic.Anthropic()
    system = app.DOMAIN_INSTRUCTIONS + "\n\n" + app.OPENUI_PROMPT
    tool: anthropic.types.ToolParam = {
        "name": "list_deployments",
        "description": "List Kubernetes deployments.",
        "input_schema": {"type": "object", "properties": {"namespace": {"type": "string"}}},
    }
    messages: list[anthropic.types.MessageParam] = [
        {"role": "user", "content": QUESTION},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "list_deployments",
                    "input": {"namespace": "shop"},
                },
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": json.dumps(ROWS)},
            ],
        },
    ]
    if "--long" in sys.argv:
        messages[0] = {
            "role": "user",
            "content": QUESTION
            + " Give a very detailed answer: a table, a chart, one card per deployment,"
            " and a long written analysis of each deployment.",
        }
    if "--inline" in sys.argv:
        messages = [{"role": "user", "content": QUESTION + "\n\nData: " + json.dumps(ROWS)}]
    if "--short-system" in sys.argv:
        system = app.DOMAIN_INSTRUCTIONS
    start = time.monotonic()
    stamps: list[tuple[int, str, int]] = []
    with client.messages.stream(
        model=model,
        max_tokens=4000,
        system=system,
        tools=[tool],
        messages=messages,
        extra_body={"thinking": {"type": "between_tools"}} if "--no-thinking" in sys.argv else None,
    ) as stream:
        for event in stream:
            now = round((time.monotonic() - start) * 1000)
            if event.type == "content_block_delta" and "--deltas" in sys.argv:
                print(now, event.delta.type)
            if event.type == "content_block_delta":
                size = len(getattr(event.delta, "text", "") or getattr(event.delta, "thinking", ""))
                stamps.append((now, event.delta.type, size))
            elif event.type == "content_block_start":
                print(f"{now:>6} ms block start {event.content_block.type}")
    text = [s for s in stamps if s[1] == "text_delta"]
    if text:
        chars = sum(s[2] for s in text)
        print(f"{model}: {len(text)} text deltas, {chars} chars, first {text[0][0]} ms, ", end="")
        print(f"last {text[-1][0]} ms, span {text[-1][0] - text[0][0]} ms")


if __name__ == "__main__":
    main(sys.argv[1])

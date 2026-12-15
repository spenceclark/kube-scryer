"""Measure how text deltas arrive over time, outside the AG-UI adapter.

Usage: uv run python stream_timing.py MODEL [plain|app] [default|off|low]
  plain: bare agent, short prompt.  app: the spike-1 agent (OpenUI prompt + tool).
"""

import asyncio
import sys
import time

from pydantic_ai import Agent
from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPartDelta, ThinkingPartDelta
from pydantic_ai.settings import ModelSettings

PLAIN_PROMPT = "Write a 12-row markdown table of fictional Kubernetes deployments with 4 columns."
APP_PROMPT = "Which deployments in shop have fewer available replicas than desired?"


async def main(model: str, mode: str, thinking: str) -> None:
    settings = ModelSettings()
    if thinking == "off":
        settings = ModelSettings(thinking=False)
    elif thinking == "low":
        settings = ModelSettings(thinking="low")
    if mode == "app":
        import app  # noqa: PLC0415 - optional heavy import

        agent: Agent[None, str] = app.agent
        prompt = APP_PROMPT
    else:
        agent = Agent(model)
        prompt = PLAIN_PROMPT
    start = time.monotonic()
    stamps: dict[str, list[int]] = {"text": [], "thinking": []}
    async with agent.run_stream_events(prompt, model=model, model_settings=settings) as events:
        async for event in events:
            now = round((time.monotonic() - start) * 1000)
            if isinstance(event, PartDeltaEvent):
                if isinstance(event.delta, TextPartDelta):
                    stamps["text"].append(now)
                elif isinstance(event.delta, ThinkingPartDelta):
                    stamps["thinking"].append(now)
            elif isinstance(event, PartStartEvent):
                print(f"{now:>6} ms part start: {type(event.part).__name__}")
    for kind, ts in stamps.items():
        if ts:
            print(f"{model} {mode} thinking={thinking} {kind}: {len(ts)} deltas, ", end="")
            print(f"first {ts[0]} ms, last {ts[-1]} ms, span {ts[-1] - ts[0]} ms")


if __name__ == "__main__":
    args = [*sys.argv[1:], "plain", "default"]
    asyncio.run(main(args[0], args[1], args[2]))

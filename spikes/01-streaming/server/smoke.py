"""Check which model providers have working credentials. Never prints key values."""

import sys

from pydantic_ai import Agent


def main(models: list[str]) -> None:
    for model in models:
        try:
            result = Agent(model).run_sync("Reply with the single word: pong")
            print(model, "OK", result.output.strip()[:40])
        except Exception as exc:
            print(model, "FAIL", type(exc).__name__, str(exc)[:200])


if __name__ == "__main__":
    main(sys.argv[1:])

"""Show how an AG-UI request body from the browser is rebuilt into Pydantic AI message history.

Usage: uv run python check_history.py ../evidence/followup-request-body.json
"""

import sys
from pathlib import Path

from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.ui.ag_ui import AGUIAdapter


def main(path: str) -> None:
    run_input = AGUIAdapter.build_run_input(Path(path).read_bytes())
    history = AGUIAdapter.load_messages(run_input.messages)
    calls: set[str] = set()
    returns: set[str] = set()
    for message in history:
        kind = "request" if isinstance(message, ModelRequest) else "response"
        for part in message.parts:
            detail = ""
            if isinstance(part, ToolCallPart):
                calls.add(part.tool_call_id)
                detail = f"{part.tool_name} id={part.tool_call_id} args={part.args}"
            elif isinstance(part, ToolReturnPart):
                returns.add(part.tool_call_id)
                detail = f"id={part.tool_call_id} content={str(part.content)[:70]}"
            print(f"{kind:8} {type(part).__name__:16} {detail}")
        assert isinstance(message, ModelRequest | ModelResponse)
    print("tool calls matched by a ToolReturnPart:", sorted(calls & returns))
    print("tool calls with no return (orphaned):", sorted(calls - returns))


if __name__ == "__main__":
    main(sys.argv[1])

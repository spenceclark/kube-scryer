"""Turns one streamed run into stored messages, whichever way the run ends."""

import uuid
from typing import Any

from ag_ui.core import (
    BaseEvent,
    RunErrorEvent,
    TextMessageContentEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)

from kubescryer.storage import Message

CANCELLED = '{"error": "Cancelled before this finished."}'


class TurnRecorder:
    """Rebuilds AG-UI messages from the events sent to the browser.

    Working from the events, rather than from the agent's final result, means a cancelled or failed
    run is stored exactly as far as the user saw it.
    """

    def __init__(self) -> None:
        self.failed = False
        self._messages: list[Message] = []
        self._calls: dict[str, dict[str, Any]] = {}
        self._answered: set[str] = set()

    def record(self, event: BaseEvent) -> None:
        match event:
            case TextMessageStartEvent():
                self._messages.append({"id": event.message_id, "role": "assistant", "content": ""})
            case TextMessageContentEvent():
                self._assistant()["content"] += event.delta
            case ToolCallStartEvent():
                call = {
                    "id": event.tool_call_id,
                    "type": "function",
                    "function": {"name": event.tool_call_name, "arguments": ""},
                }
                self._calls[event.tool_call_id] = call
                self._assistant(event.parent_message_id).setdefault("toolCalls", []).append(call)
            case ToolCallArgsEvent():
                if call := self._calls.get(event.tool_call_id):
                    call["function"]["arguments"] += event.delta
            case ToolCallResultEvent():
                content = event.content if isinstance(event.content, str) else str(event.content)
                self._answer(event.tool_call_id, event.message_id, content)
            case RunErrorEvent():
                self.failed = True
            case _:
                pass

    def finish(self) -> list[Message]:
        """The turn's messages. Unanswered tool calls get a result, so nothing looks in progress."""
        for call_id in self._calls:
            if call_id not in self._answered:
                self._answer(call_id, f"{call_id}-cancelled", CANCELLED)
        return [
            m
            for m in self._messages
            if m["role"] != "assistant" or m["content"].strip() or m.get("toolCalls")
        ]

    def _assistant(self, message_id: str | None = None) -> Message:
        """The assistant message being written; a tool result ends the previous one."""
        if not self._messages or self._messages[-1]["role"] != "assistant":
            fresh = message_id or str(uuid.uuid4())
            self._messages.append({"id": fresh, "role": "assistant", "content": ""})
        return self._messages[-1]

    def _answer(self, call_id: str, message_id: str, content: str) -> None:
        self._answered.add(call_id)
        self._messages.append(
            {"id": message_id, "role": "tool", "toolCallId": call_id, "content": content}
        )

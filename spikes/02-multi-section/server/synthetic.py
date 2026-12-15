"""A scripted AG-UI stream with explicit section and tool boundaries (no model involved).

It establishes what the OpenUI Agent Interface does with several text segments separated by
tool calls in one turn, independent of any model's tendency to interleave.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator

from ag_ui.core import (
    AssistantMessage,
    BaseEvent,
    FunctionCall,
    Message,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCall,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
    ToolMessage,
)

SECTION_UNHEALTHY = """root = Card([h, warn, t])
h = CardHeader("Unhealthy deployments", "2 of 6 deployments below desired replicas")
warn = Callout("warning", "checkout is down", "0 of 2 replicas available in shop")
t = Table([Col("Namespace", ["shop", "shop"]), Col("Deployment", ["checkout", "cart"]), \
Col("Available", [0, 1], "number"), Col("Desired", [2, 2], "number")])
"""

SECTION_CPU = """root = Card([h, chart, note])
h = CardHeader("CPU requests by namespace", "Sum of container CPU requests, millicores")
chart = BarChart(["batch", "platform", "shop"], [Series("CPU requests (m)", [8000, 2100, 1250])])
note = TextContent("batch requests 70% of all CPU requested across the three namespaces.", "small")
"""

SECTION_ENDPOINTS = """root = Card([h, t])
h = CardHeader("Services with no ready endpoints", "2 of 4 services")
t = Table([Col("Namespace", ["shop", "shop"]), \
Col("Service", ["checkout", "legacy-search"]), Col("Not ready", [2, 0], "number"), \
Col("Likely cause", ["pods not ready", "selector matches no pods"])])
"""

SECTION_ENDPOINTS_FAILED = """root = Card([h, c])
h = CardHeader("Services with no ready endpoints")
c = Callout("error", "Endpoint data unavailable", "Listing EndpointSlices failed: forbidden. \
Results above are unaffected.")
"""


class Script:
    """Builds AG-UI events and the equivalent stored message list for replay."""

    def __init__(self, thread_id: str, run_id: str, chunk_delay: float) -> None:
        self.thread_id = thread_id
        self.run_id = run_id
        self.chunk_delay = chunk_delay
        self.messages: list[Message] = []

    async def section(self, program: str, *, cut_at: int | None = None) -> AsyncIterator[BaseEvent]:
        message_id = str(uuid.uuid4())
        text = program if cut_at is None else program[:cut_at]
        yield TextMessageStartEvent(message_id=message_id, role="assistant")
        for i in range(0, len(text), 24):
            yield TextMessageContentEvent(message_id=message_id, delta=text[i : i + 24])
            await asyncio.sleep(self.chunk_delay)
        yield TextMessageEndEvent(message_id=message_id)
        self.messages.append(AssistantMessage(id=message_id, role="assistant", content=text))

    async def tool(self, name: str, result: object, delay: float) -> AsyncIterator[BaseEvent]:
        call_id = f"call_{uuid.uuid4().hex[:12]}"
        args = json.dumps({"namespace": ""})
        yield ToolCallStartEvent(tool_call_id=call_id, tool_call_name=name)
        yield ToolCallArgsEvent(tool_call_id=call_id, delta=args)
        yield ToolCallEndEvent(tool_call_id=call_id)
        await asyncio.sleep(delay)
        content = json.dumps(result)
        yield ToolCallResultEvent(
            message_id=str(uuid.uuid4()), tool_call_id=call_id, content=content, role="tool"
        )
        call = ToolCall(
            id=call_id, type="function", function=FunctionCall(name=name, arguments=args)
        )
        self.messages.append(
            AssistantMessage(id=str(uuid.uuid4()), role="assistant", tool_calls=[call])
        )
        self.messages.append(
            ToolMessage(id=str(uuid.uuid4()), role="tool", tool_call_id=call_id, content=content)
        )


async def run(
    variant: str, thread_id: str, run_id: str, slow_seconds: float, chunk_delay: float = 0.03
) -> tuple[AsyncIterator[BaseEvent], Script]:
    """Return the event stream for a variant and the script that records its messages."""
    script = Script(thread_id, run_id, chunk_delay)

    endpoints = "services_without_ready_endpoints"
    # Each variant is a list of steps: tool calls and sections, in stream order.
    steps: list[AsyncIterator[BaseEvent]] = [
        script.tool("list_deployments", {"unhealthy": 2}, 0.3),
        script.section(SECTION_UNHEALTHY),
        script.tool("cpu_requests_by_namespace", {"batch": 8000}, 0.3),
        script.section(SECTION_CPU),
    ]
    if variant == "fail":  # later retrieval fails: reported in its own section
        steps += [
            script.tool(endpoints, {"error": "forbidden"}, slow_seconds),
            script.section(SECTION_ENDPOINTS_FAILED),
        ]
    elif variant == "truncated":  # the model stops mid-program in the third section
        steps += [
            script.tool(endpoints, {"rows": 2}, slow_seconds),
            script.section(SECTION_ENDPOINTS, cut_at=150),
        ]
    elif variant != "crash":
        steps += [
            script.tool(endpoints, {"rows": 2}, slow_seconds),
            script.section(SECTION_ENDPOINTS),
        ]

    async def events() -> AsyncIterator[BaseEvent]:
        yield RunStartedEvent(thread_id=thread_id, run_id=run_id)
        for step in steps:
            async for event in step:
                yield event
        if variant == "crash":  # hard failure after two sections: the run errors mid-turn
            await asyncio.sleep(slow_seconds)
            yield RunErrorEvent(message="Endpoint retrieval crashed (synthetic)")
            return
        yield RunFinishedEvent(thread_id=thread_id, run_id=run_id)

    return events(), script

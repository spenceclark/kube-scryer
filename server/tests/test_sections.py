from collections.abc import AsyncIterator

import pytest
from ag_ui.core import (
    BaseEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from kubescryer.sections import one_program_per_message


async def split(text: str, size: int) -> list[str]:
    async def events() -> AsyncIterator[BaseEvent]:
        yield TextMessageStartEvent(message_id="m")
        for at in range(0, len(text), size):
            yield TextMessageContentEvent(message_id="m", delta=text[at : at + size])
        yield TextMessageEndEvent(message_id="m")

    messages: dict[str, str] = {}
    ended: list[str] = []
    async for event in one_program_per_message(events()):
        if isinstance(event, TextMessageStartEvent):
            messages[event.message_id] = ""
        elif isinstance(event, TextMessageContentEvent):
            assert event.delta
            messages[event.message_id] += event.delta
        elif isinstance(event, TextMessageEndEvent):
            ended.append(event.message_id)
    assert ended == list(messages)
    return list(messages.values())


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
async def test_two_programs_become_two_messages(size: int) -> None:
    first = 'root = Card([a])\na = TextContent("the root = word, and\\nroot = in a string")\n'
    second = "root = Card([b])\nb = TextContent()"
    parts = await split(f"{first}\n{second}", size)
    assert [p.strip() for p in parts] == [first.strip(), second]


@pytest.mark.parametrize("size", [1, 5, 1000])
async def test_one_program_is_untouched(size: int) -> None:
    for text in (
        "root = Card([])",
        "Thinking.\nroot = Card([rooted])\nrooted = X()\nro",
        "no program",
    ):
        assert await split(text, size) == [text]


async def test_the_divider_between_programs_is_dropped() -> None:
    parts = await split("root = Card([])\n\n---\n\nroot = Card([1])", 1000)
    assert [p.strip() for p in parts] == ["root = Card([])", "root = Card([1])"]

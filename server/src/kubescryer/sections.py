"""One program per message, whatever the model does.

The model is asked to write each section between tool calls, but sometimes it writes two programs
in one go. The renderer would keep only one of them, so a second `root =` starts a new message.
"""

import re
import uuid
from collections.abc import AsyncGenerator, AsyncIterator

from ag_ui.core import (
    BaseEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)

ROOT = re.compile(r"^root[ \t]*=", re.MULTILINE)
# The end of the text so far, if it could still turn into a `root =` line.
MAYBE_ROOT = re.compile(r"(?:^|\n)(?:r|ro|roo|root[ \t]*)?\Z")
DIVIDER = re.compile(r"^\s*(?:---+|```\w*)\s*$", re.MULTILINE)


class _Splitter:
    def __init__(self) -> None:
        self.held = ""
        self.has_root = False
        self.line_start = True

    def feed(self, delta: str) -> list[str | None]:
        """Text to send on. None means: end this message and start another."""
        text = self.held + delta
        out: list[str | None] = []
        while match := self._root(text):
            before, text = text[: match.start()], text[match.start() :]
            if self.has_root:
                out += [DIVIDER.sub("", before), None]
            else:
                out.append(before)
            self.has_root = True
            # Step over this `root =`, so the next search finds only a later one.
            out.append(text[: match.end() - match.start()])
            text = text[match.end() - match.start() :]
            self.line_start = False
        tail = MAYBE_ROOT.search(text)
        cut = tail.start() if tail and (self.line_start or tail[0].startswith("\n")) else len(text)
        self.held = text[cut:]
        out.append(text[:cut])
        if text[:cut]:
            self.line_start = text[:cut].endswith("\n")
        return [part for part in out if part != ""]

    def _root(self, text: str) -> re.Match[str] | None:
        match = ROOT.search(text)
        if match and match.start() == 0 and not self.line_start:
            return ROOT.search(text, 1)
        return match


async def one_program_per_message(events: AsyncIterator[BaseEvent]) -> AsyncGenerator[BaseEvent]:
    splitter = _Splitter()
    message_id = ""
    async for event in events:
        if isinstance(event, TextMessageStartEvent):
            splitter, message_id = _Splitter(), event.message_id
            yield event
        elif isinstance(event, TextMessageContentEvent):
            for part in splitter.feed(event.delta):
                if part is not None:
                    yield TextMessageContentEvent(message_id=message_id, delta=part)
                    continue
                yield TextMessageEndEvent(message_id=message_id)
                message_id = str(uuid.uuid4())
                yield TextMessageStartEvent(message_id=message_id)
        elif isinstance(event, TextMessageEndEvent):
            if splitter.held:
                yield TextMessageContentEvent(message_id=message_id, delta=splitter.held)
            yield TextMessageEndEvent(message_id=message_id)
        else:
            yield event

"""Runs the user can inspect, in memory only: the trace, the requests, and opted-in bodies.

Everything here happens on the event loop, so nothing needs a lock.
"""

import asyncio
import time
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal

from opentelemetry.trace import Span
from pydantic import BaseModel

type Outcome = Literal[
    "sent",  # handed to the network, no answer yet
    "answering",  # the answer has started
    "answered",
    "refused",  # an HTTP error, or a redirect
    "failed",  # no connection, or it broke
    "cancelled",
    "unknown",  # the run ended first
]
type Body = Literal[
    "not_captured",  # the user did not ask for it
    "complete",
    "partial",  # only the beginning fitted
    "unavailable",  # asked for, but it could not be read
    "cleared",
    "expired",
    "evicted",  # made room for newer ones
]
type Value = str | int | float | bool


@dataclass(frozen=True)
class Limits:
    body_bytes: int = 1024 * 1024
    total_bytes: int = 16 * 1024 * 1024
    seconds_after_run: float = 15 * 60
    runs: int = 50
    records_per_run: int = 200


class SpanRecord(BaseModel):
    """One step of a run, holding only what spans.py allows."""

    id: str
    parent: str | None
    name: str
    started_at: float
    ended_at: float | None = None
    failed: bool = False
    attributes: dict[str, Value] = {}


class RequestRecord(BaseModel):
    """One attempt to send one HTTP request to the model provider."""

    number: int
    span: str | None  # the model request it belongs to
    attempt: int  # 1 is the first; more are retries and redirects of the same model request
    destination: str  # scheme, host and port
    model: str
    started_at: float
    ended_at: float | None = None
    bytes: int | None  # None when the body could not be seen
    tool_result_bytes: int  # an estimate: the results known by then, before the provider's encoding
    outcome: Outcome = "sent"
    status: int | None = None
    body: Body
    redacted: bool = False  # a token of ours was in the body and was taken out of the copy


class RunRecord(BaseModel):
    run_id: str
    thread_id: str
    context: str
    started_at: float
    ended_at: float | None = None
    capture: bool
    expires_at: float | None = None
    first_visual_ms: int | None = None
    incomplete: list[str] = []  # why something may be missing from this record
    spans: list[SpanRecord] = []
    requests: list[RequestRecord] = []


@dataclass
class Recorder:
    """Collects one run while it happens."""

    store: InspectorStore
    run: RunRecord
    model: str
    secrets: tuple[bytes, ...]
    tool_result_bytes: int
    bodies: dict[int, bytes] = field(default_factory=dict[int, bytes])
    capturing: bool = False
    root: Span | None = None  # the span of the whole run, while it is open

    def problem(self, text: str) -> None:
        if text not in self.run.incomplete:
            self.run.incomplete.append(text)

    def request(self, destination: str, span: str | None, body: bytes | None) -> RequestRecord:
        """Called with the body as it is about to be sent; None when it cannot be read."""
        requests = self.run.requests
        known = sum(r.span == span for r in requests) if span else 0
        record = RequestRecord(
            number=len(requests) + 1,
            span=span,
            attempt=known + 1,
            destination=destination,
            model=self.model,
            started_at=time.time(),
            bytes=None if body is None else len(body),
            tool_result_bytes=self.tool_result_bytes,
            body="not_captured",
        )
        requests.append(record)
        if self.capturing:
            self._keep(record, body)
        return record

    def _keep(self, record: RequestRecord, body: bytes | None) -> None:
        if body is None:
            record.body = "unavailable"
            return
        shown = body
        for secret in self.secrets:
            shown = shown.replace(secret, b"[redacted]")
        record.redacted = shown != body
        limits = self.store.limits
        record.body = "complete" if len(shown) <= limits.body_bytes else "partial"
        self.bodies[record.number] = shown[: limits.body_bytes]
        self.store.make_room()

    def forget(
        self, why: Literal["cleared", "expired", "evicted"], number: int | None = None
    ) -> int:
        """Drop one body, or all of them. Says how many bytes that freed."""
        freed = 0
        for record in self.run.requests:
            if number in {None, record.number} and record.number in self.bodies:
                freed += len(self.bodies.pop(record.number))
                record.body = why
        return freed

    def stop_capturing(self) -> None:
        self.capturing = False
        self.forget("cleared")

    def first_visual(self, ms: int) -> None:
        """Measured in the browser, so it can arrive at any time. The first one counts."""
        if self.run.first_visual_ms is None:
            self.run.first_visual_ms = ms
            if self.root:
                self.root.set_attribute("kubescryer.ui.first_visualisation_ms", ms)

    def span_ended(self, span: SpanRecord) -> None:
        for request in self.run.requests:
            if request.span == span.id and request.outcome == "answering":
                request.outcome = "unknown" if span.failed else "answered"
                request.ended_at = request.ended_at or span.ended_at

    def finish(self) -> None:
        now = time.time()
        self.run.ended_at = now
        self.capturing = False
        steps = {s.id: s for s in self.run.spans}
        for request in self.run.requests:
            around = steps.get(request.span or "")
            if request.outcome == "answering" and around and around.ended_at and not around.failed:
                request.outcome = "answered"
            elif request.ended_at is None or request.outcome == "answering":
                request.outcome = "unknown"
            request.ended_at = request.ended_at or now
        for span in self.run.spans:
            if span.ended_at is None:
                span.ended_at, span.failed = now, True
                self.problem("Some steps were cut off, so their details are missing")
        if self.run.capture:
            self.run.expires_at = now + self.store.limits.seconds_after_run
            self.store.expire_later()


# The run that the code below it belongs to. Set for every run, to None when nobody is looking.
current_recorder: ContextVar[Recorder | None] = ContextVar("kubescryer_recorder", default=None)


class InspectorStore:
    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self._runs: dict[str, Recorder] = {}

    def start(  # noqa: PLR0913  (all of it describes the one run)
        self,
        *,
        run_id: str,
        thread_id: str,
        context: str,
        model: str,
        capture: bool,
        secrets: Iterable[str],
        tool_result_bytes: int,
    ) -> Recorder:
        run = RunRecord(
            run_id=run_id,
            thread_id=thread_id,
            context=context,
            started_at=time.time(),
            capture=capture,
        )
        # Very short values would be found all over the place by chance.
        hidden = tuple(s.encode() for s in secrets if len(s) >= 8)
        recorder = Recorder(self, run, model, hidden, tool_result_bytes, capturing=capture)
        self._runs[run_id] = recorder
        done = [r for r in self._runs.values() if r.run.ended_at]
        for old in done[: max(0, len(self._runs) - self.limits.runs)]:
            del self._runs[old.run.run_id]
        return recorder

    def of_thread(self, thread_id: str) -> list[Recorder]:
        self.expire()
        return [r for r in self._runs.values() if r.run.thread_id == thread_id]

    def get(self, thread_id: str, run_id: str) -> Recorder | None:
        """Only with the right conversation, so one never shows what another one sent."""
        return next((r for r in self.of_thread(thread_id) if r.run.run_id == run_id), None)

    # Bodies ------------------------------------------------------------------------------

    def make_room(self) -> None:
        total = sum(len(b) for r in self._runs.values() for b in r.bodies.values())
        for recorder in self._runs.values():  # oldest run first, and its oldest request first
            for number in list(recorder.bodies):
                if total <= self.limits.total_bytes:
                    return
                total -= recorder.forget("evicted", number)

    def expire(self) -> None:
        now = time.time()
        for recorder in self._runs.values():
            if recorder.run.expires_at and recorder.run.expires_at <= now:
                recorder.forget("expired")

    def expire_later(self) -> None:
        """So that nothing stays in memory just because nobody looks."""
        asyncio.get_running_loop().call_later(self.limits.seconds_after_run + 0.1, self.expire)

    def clear_bodies(self, *, keep_context: str | None = None) -> None:
        for recorder in self._runs.values():
            if keep_context is None or recorder.run.context != keep_context:
                recorder.stop_capturing()

    def clear(self) -> None:
        self.clear_bodies()
        self._runs.clear()

    def forget_thread(self, thread_id: str) -> None:
        for recorder in self.of_thread(thread_id):
            recorder.stop_capturing()
            del self._runs[recorder.run.run_id]

"""The last point where KubeScryer sees a request before it goes to the model provider.

Everything here uses public hooks of the HTTP client that the provider's own library sends with, so
a retry by that library, or a redirect, is seen like any other request. The request is only looked
at: if that fails, it is sent all the same, and the gap is recorded.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx2
from opentelemetry.trace import get_current_span
from pydantic_ai.models import get_user_agent

from kubescryer.inspector.records import Outcome, RequestRecord, current_recorder

_RECORD = "kubescryer_request"
NOT_SEEN = "A request to the model could not be inspected"


def _finish(record: RequestRecord, outcome: Outcome) -> None:
    if record.ended_at is None:
        record.ended_at = time.time()
        record.outcome = outcome


def _outcome(error: BaseException) -> Outcome:
    return "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"


class _Watched(httpx2.AsyncByteStream):
    """The same answer, chunk by chunk, with a note of how it ended."""

    def __init__(self, stream: httpx2.AsyncByteStream, record: RequestRecord) -> None:
        self._stream = stream
        self._record = record

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._stream:
                yield chunk
        except GeneratorExit:
            raise
        except BaseException as e:
            _finish(self._record, _outcome(e))
            raise
        _finish(self._record, "answered")

    async def aclose(self) -> None:
        await self._stream.aclose()
        # Libraries stop reading once they have the last event, so this can be a full answer or a
        # cut one. Which of the two is known when the model request around it ends.
        _finish(self._record, "answering")


async def _before(request: httpx2.Request) -> None:
    recorder = current_recorder.get()
    if recorder is None:
        return
    try:
        url = request.url
        port = f":{url.port}" if url.port else ""
        destination = f"{url.scheme}://{url.host}{port}"  # the rest of an address can hold a token
        try:
            body = request.content
        except httpx2.RequestNotRead:  # sent piece by piece; reading it here would change it
            body = None
            recorder.problem(NOT_SEEN)
        span = get_current_span().get_span_context()
        record = recorder.request(
            destination, format(span.span_id, "016x") if span.is_valid else None, body
        )
        request.extensions = {**request.extensions, _RECORD: record}
    except Exception:
        recorder.problem(NOT_SEEN)


async def _after(response: httpx2.Response) -> None:
    record: RequestRecord | None = response.request.extensions.get(_RECORD)
    if record is None:
        return
    record.status = response.status_code
    if not response.is_success:
        _finish(record, "refused")
        return
    record.outcome = "answering"
    if isinstance(response.stream, httpx2.AsyncByteStream):
        response.stream = _Watched(response.stream, record)


class InspectedClient(httpx2.AsyncClient):
    """Pydantic AI's own defaults, plus the two hooks."""

    def __init__(self, *, timeout: float = 600, **options: Any) -> None:
        super().__init__(
            timeout=httpx2.Timeout(timeout, connect=5),
            limits=httpx2.Limits(max_connections=1000, max_keepalive_connections=100),
            headers={"User-Agent": get_user_agent()},
            event_hooks={"request": [_before], "response": [_after]},
            **options,
        )

    async def send(self, request: httpx2.Request, **options: Any) -> httpx2.Response:
        recorder = current_recorder.get()
        known = len(recorder.run.requests) if recorder else 0
        try:
            return await super().send(request, **options)
        except BaseException as e:
            # A redirect makes new request objects, so look at what this call added.
            for record in recorder.run.requests[known:] if recorder else []:
                _finish(record, _outcome(e))
            raise

"""What the inspector in the browser asks for. Only there while the setting is on."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from kubescryer.inspector.records import Body, InspectorStore, Recorder, RunRecord, SpanRecord

INSPECTOR_PATH = "/api/inspector"


class Totals(BaseModel):
    """Sums over the steps. `None` is "not known", which is never the same as 0."""

    model_requests: int
    tool_calls: int
    input_tokens: int | None
    cache_read_tokens: int | None
    output_tokens: int | None
    tokens_complete: bool  # false: some model request never said what it used
    read_bytes: int | None  # JSON read from the cluster, before anything was left out
    result_bytes: int | None  # the same lookups, as given to the model
    reduction: float | None
    submitted_bytes: int | None
    submitted_complete: bool
    tool_result_bytes: int  # an estimate of the cluster data in all requests, repeats included


class RunOut(RunRecord):
    totals: Totals


class BodyOut(BaseModel):
    state: Body
    redacted: bool
    text: str | None


class FirstVisual(BaseModel):
    ms: int = Field(ge=0, le=600_000)


def _sum(spans: list[SpanRecord], key: str) -> int | None:
    values = [v for s in spans if isinstance(v := s.attributes.get(key), int)]
    return sum(values) if values else None


def totals(run: RunRecord) -> Totals:
    chats = [s for s in run.spans if s.name == "chat"]
    tools = [s for s in run.spans if s.name == "execute_tool"]
    original = "kubescryer.payload.original_bytes"
    compared = [s for s in tools if original in s.attributes]
    read = _sum(compared, original)
    result = _sum(compared, "kubescryer.payload.projected_bytes")
    seen = [r.bytes for r in run.requests if r.bytes is not None]
    return Totals(
        model_requests=len(chats),
        tool_calls=len(tools),
        input_tokens=_sum(chats, "gen_ai.usage.input_tokens"),
        cache_read_tokens=_sum(chats, "gen_ai.usage.cache_read.input_tokens"),
        output_tokens=_sum(chats, "gen_ai.usage.output_tokens"),
        # A model request that was cut off reports what it had used by then.
        tokens_complete=all(
            "gen_ai.usage.output_tokens" in s.attributes and s.ended_at and not s.failed
            for s in chats
        )
        and not any(r.outcome in {"cancelled", "unknown"} for r in run.requests),
        read_bytes=read,
        result_bytes=result,
        reduction=1 - result / read if read and result is not None else None,
        submitted_bytes=sum(seen) if seen else None,
        submitted_complete=len(seen) == len(run.requests),
        tool_result_bytes=sum(r.tool_result_bytes for r in run.requests),
    )


def inspector_routes(store: InspectorStore, is_on: Callable[[], bool]) -> APIRouter:
    def require_on() -> None:
        if not is_on():
            raise HTTPException(404, "The inspector is off in Settings")

    router = APIRouter(prefix=INSPECTOR_PATH, dependencies=[Depends(require_on)])

    async def find(thread_id: str, run_id: str) -> Recorder:
        if found := store.get(thread_id, run_id):
            return found
        raise HTTPException(404, "Nothing is kept about this answer")

    @router.get("/{thread_id}")
    async def runs(thread_id: str) -> list[RunOut]:
        return [
            RunOut(**r.run.model_dump(), totals=totals(r.run)) for r in store.of_thread(thread_id)
        ]

    @router.get("/{thread_id}/{run_id}/requests/{number}")
    async def body(found: Annotated[Recorder, Depends(find)], number: int) -> BodyOut:
        record = next((r for r in found.run.requests if r.number == number), None)
        if record is None:
            raise HTTPException(404, "There is no such request")
        kept = found.bodies.get(number)
        return BodyOut(
            state=record.body,
            redacted=record.redacted,
            text=None if kept is None else kept.decode(errors="replace"),
        )

    @router.delete("/{thread_id}/{run_id}/bodies", status_code=204)
    async def clear_run(found: Annotated[Recorder, Depends(find)]) -> None:
        found.stop_capturing()

    @router.delete("", status_code=204)
    async def clear_bodies(keep_context: str | None = None) -> None:
        store.clear_bodies(keep_context=keep_context)

    @router.post("/{thread_id}/first-visual", status_code=204)
    async def first_visual(thread_id: str, seen: FirstVisual) -> None:
        if recorders := store.of_thread(thread_id):
            recorders[-1].first_visual(seen.ms)

    _ = (runs, body, clear_run, clear_bodies, first_visual)
    return router

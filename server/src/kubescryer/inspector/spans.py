"""The trace of a run: Pydantic AI's spans, reduced to an allowlist of numbers and fixed words.

Pydantic AI is told to leave content out, but that is not what this relies on. Every span is built
anew from the keys below, each with a check on its value, and only the copy is kept or exported. A
name, an event, an error text or an attribute that is not listed here cannot get through.
"""

import re
import time
from collections.abc import Callable, Collection, Sequence
from typing import Any, override

import httpx2
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.propagate import set_global_textmap
from opentelemetry.propagators.composite import CompositePropagator
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.models.instrumented import InstrumentationSettings

from kubescryer.inspector.lookup import CUSTOM, KINDS
from kubescryer.inspector.records import Recorder, SpanRecord, Value, current_recorder
from kubescryer.log import log

type Check = Callable[[object], Value | None]

OPERATIONS = {"invoke_agent", "chat", "execute_tool"}
OTHER = "other"


def _count(value: object) -> Value | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _number(value: object) -> Value | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def _flag(value: object) -> Value | None:
    return value if isinstance(value, bool) else None


def _one_of(*allowed: str) -> Check:
    return lambda value: value if isinstance(value, str) and value in allowed else None


def _model(value: object) -> Value | None:
    """The user's own setting, or the provider's word for it: a name, and nothing like a text."""
    valid = isinstance(value, str) and re.fullmatch(r"[\w.:/@-]{1,100}", value)
    return value if valid and isinstance(value, str) else None


_COUNTS = (
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.cache_creation.input_tokens",
    "kubescryer.payload.original_bytes",
    "kubescryer.payload.projected_bytes",
    "kubescryer.projection.blocked_field_count",
    "kubescryer.projection.selected_field_count",
    "kubescryer.resource.count",
    "kubescryer.inference.attempts",
    "kubescryer.inference.request_body_bytes",
    "kubescryer.ui.first_visualisation_ms",
)
ALLOWED: dict[str, Check] = {
    "gen_ai.operation.name": _one_of(*OPERATIONS),
    "gen_ai.provider.name": _one_of(
        "anthropic", "openai", "gcp.gemini", "google", "openrouter", "ollama"
    ),
    "gen_ai.request.model": _model,
    "gen_ai.response.model": _model,
    "operation.cost": _number,
    "kubescryer.policy.decision": _one_of("allowed", "not_shared", "over_budget", "failed"),
    "kubescryer.resource.kind": _one_of(*KINDS, CUSTOM),
    "kubescryer.projection.enabled": _flag,
    "kubescryer.schema.cache_hit": _flag,
    **dict.fromkeys(_COUNTS, _count),
}


class Allowlist:
    def __init__(self, tools: Collection[str]) -> None:
        self._tools = tools  # the model sometimes calls one that it made up

    def attributes(self, found: dict[str, Any]) -> dict[str, Value]:
        kept: dict[str, Value] = {}
        for key, value in found.items():
            if key == "gen_ai.tool.name":
                kept[key] = value if value in self._tools else OTHER
            elif (check := ALLOWED.get(key)) and (safe := check(value)) is not None:
                kept[key] = safe
        return kept


def _hex(span_id: int) -> str:
    return format(span_id, "016x")


def _seconds(nanoseconds: int | None) -> float:
    return nanoseconds / 1e9 if nanoseconds else time.time()


class _Collector(SpanProcessor):
    def __init__(self, allow: Allowlist, export: SpanProcessor | None, resource: Resource) -> None:
        self._allow = allow
        self._export = export
        self._resource = resource
        self._open: dict[int, tuple[Recorder, SpanRecord]] = {}

    @override
    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        recorder = current_recorder.get()
        if recorder is None or span.context is None:
            return
        if len(recorder.run.spans) >= recorder.store.limits.records_per_run:
            recorder.problem("There were too many steps to keep them all")
            return
        attributes = self._allow.attributes(dict(span.attributes or {}))
        record = SpanRecord(
            id=_hex(span.context.span_id),
            parent=_hex(span.parent.span_id) if span.parent else None,
            name=str(attributes.get("gen_ai.operation.name", OTHER)),
            started_at=_seconds(span.start_time),
            attributes=attributes,
        )
        recorder.run.spans.append(record)
        self._open[span.context.span_id] = (recorder, record)
        if span.parent is None:
            recorder.root = span
            for left in [i for i, (r, _) in self._open.items() if r.run.ended_at]:
                del self._open[left]  # a cancelled run can leave steps that never end

    @override
    def on_end(self, span: ReadableSpan) -> None:
        if span.context is None or not (found := self._open.pop(span.context.span_id, None)):
            return
        recorder, record = found
        attributes = self._allow.attributes(dict(span.attributes or {}))
        if sent := [r for r in recorder.run.requests if r.span == record.id]:
            attributes["kubescryer.inference.attempts"] = len(sent)
            if all(r.bytes is not None for r in sent):
                total = sum(r.bytes or 0 for r in sent)
                attributes["kubescryer.inference.request_body_bytes"] = total
        record.name = str(attributes.get("gen_ai.operation.name", OTHER))
        record.attributes = attributes
        record.failed = span.status.status_code is StatusCode.ERROR
        record.ended_at = _seconds(span.end_time)
        recorder.span_ended(record)
        if self._export:
            self._export.on_end(self._copy(span, record))

    def _copy(self, span: ReadableSpan, record: SpanRecord) -> ReadableSpan:
        about = record.attributes.get("gen_ai.tool.name") or record.attributes.get(
            "gen_ai.request.model"
        )
        return ReadableSpan(
            name=f"{record.name} {about}" if about else record.name,
            context=span.context,
            parent=span.parent,
            resource=self._resource,
            attributes=record.attributes,
            kind=SpanKind.CLIENT if record.name == "chat" else SpanKind.INTERNAL,
            status=Status(StatusCode.ERROR if record.failed else StatusCode.UNSET),
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=InstrumentationScope("kubescryer"),
        )

    @override
    def shutdown(self) -> None:
        if self._export:
            self._export.shutdown()

    @override
    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._export.force_flush(timeout_millis) if self._export else True


class OtlpExporter(SpanExporter):
    """OTLP over HTTP to one given address.

    The stock exporter also takes addresses, headers and credentials from OTEL_* variables, a proxy
    from HTTP_PROXY and logins from .netrc. This one uses only what it is given.
    """

    def __init__(self, endpoint: str) -> None:
        self._endpoint = endpoint
        self._http = httpx2.Client(timeout=10, trust_env=False, follow_redirects=False)

    @override
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            body = encode_spans(spans).SerializeToString()
            headers = {"Content-Type": "application/x-protobuf"}
            self._http.post(self._endpoint, content=body, headers=headers).raise_for_status()
        except Exception as e:
            log("otlp.failed", error=type(e).__name__, spans=len(spans))
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    @override
    def shutdown(self) -> None:
        self._http.close()


class Tracing:
    """A tracer of our own. The process-wide one is never used, so nothing else can listen."""

    def __init__(self, allow: Allowlist, otlp_endpoint: str | None) -> None:
        # Libraries put the trace's ids, and the run's and the conversation's, into the headers of
        # what they send. The Anthropic library does, so the provider would get them.
        set_global_textmap(CompositePropagator([]))
        resource = Resource({"service.name": "kubescryer"})  # `create` would read the environment
        export = BatchSpanProcessor(OtlpExporter(otlp_endpoint)) if otlp_endpoint else None
        self.provider = TracerProvider(
            sampler=ALWAYS_ON, resource=resource, shutdown_on_exit=otlp_endpoint is not None
        )
        self.provider.add_span_processor(_Collector(allow, export, resource))
        self.capability = Instrumentation(
            settings=InstrumentationSettings(
                tracer_provider=self.provider,
                meter_provider=NoOpMeterProvider(),
                include_content=False,
                include_binary_content=False,
                include_model_request_parameters=False,
                include_message_history=False,
            )
        )

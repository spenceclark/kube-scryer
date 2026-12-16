# KubeScryer — Spike 7: Inference transparency and OpenTelemetry

**Status:** Proposed experimental feature  
**Date:** 16 December 2026  
**Related:** KubeScryer design and initial technical spikes; Spike 6 — Schema-aware field selection.

## 1. Question and hypothesis

Can KubeScryer give users a trustworthy, local view of what information is supplied to their inference provider, alongside useful execution traces, token consumption and evidence of data minimisation, without creating a second route for sensitive cluster information to leave the machine?

The hypothesis is that Pydantic AI's OpenTelemetry (OTel) instrumentation, supplemented by a narrow provider-request capture mechanism and instrumentation of the local data-processing layer, can provide this without materially interfering with the existing ask → fetch → analyse → stream UI experience.

There are two distinct goals:

- **Operational observability:** understand agent runs, tool calls, model requests, latency, usage and failures; optionally integrate with existing OTLP infrastructure.
- **Inference transparency:** let the user inspect the actual model request content observed at the local provider boundary, including tool results and repeated conversation history, without having to install a separate tracing platform.

The second goal is not satisfied merely by showing an OTel trace or listing the tools that were called. The user needs to understand which data was retrieved locally, which data was reduced or blocked, and what was included in outgoing requests.

## 2. Scope, configuration and integration

Inspect the current repository, installed Pydantic AI version, model providers, transport configuration, streaming protocol, local persistence and any existing telemetry before implementation. Reuse existing run identifiers and configuration conventions. Do not replace the agent harness or require a new infrastructure service.

Suggested experimental configuration (adapt names to the existing settings model):

```env
KUBESCRYER_INFERENCE_INSPECTOR=false
KUBESCRYER_OTLP_EXPORT=false
```

When the inspector feature flag is on, collect bounded, content-free local traces by default and expose the inspector UI. Full request-content capture is a separate explicit per-investigation opt-in, **before** starting or rerunning a question. Do not automatically enable content capture for existing conversations or when enabling OTLP export.

| Capability | Proposed default |
|---|---|
| Inspector feature flag | Off during the spike |
| Local execution metadata (with inspector enabled) | On |
| Model request body capture | Off; explicit per-run opt-in |
| Model response body capture | Off; not required for this spike |
| Raw Kubernetes/MCP result capture in telemetry | Off; not required |
| Persistence of captured request content | Off; memory only |
| External OTLP export | Off; explicit configuration |
| Content in external telemetry | Prohibited in this spike |

The inspector must never change the model's available tools, Kubernetes permissions, projection policy or inference destination. Spike 6 may be on or off independently. Preserve all existing access restrictions, sanitisation and output limits in either mode.

If export is enabled, require an explicitly configured destination; avoid accidental auto-export through inherited environment variables or an SDK's automatic configuration. No Logfire account, collector or Jaeger installation is required for local inspection.

## 3. Proposed architecture

```text
User question → agent run (trace / investigation ID)
                    │
                    ├── MCP tools → raw cluster data (local only)
                    │                 └── policy / projection → model-facing result
                    │                     └── content-free size / decision metrics
                    │
                    ├── Pydantic AI model request → provider SDK / transport
                    │                              ├── optional local request capture
                    │                              └── inference endpoint
                    │
                    └── OpenUI streaming response → existing UI

OTel spans / safe metrics → bounded local trace store → Inspector
                       └── optional allowlisted metadata → OTLP exporter

Opt-in request capture → separate bounded in-memory store → Inspector
                         (never part of OTLP payloads)
```

Keep two different stores: ordinary trace metadata and sensitive request evidence. Correlate records using a run ID, trace/span IDs and request-attempt IDs. Do not attach captured body content to the same span objects that can be exported. Use explicit safe metadata construction (or a separately isolated telemetry pipeline), not a last-minute list of keys to redact from otherwise unrestricted spans.

## 4. Instrumentation and trace model

### Pydantic AI and OTel

Use the installed Pydantic AI version's supported instrumentation API. Current upstream documentation describes an `Instrumentation` capability and `InstrumentationSettings`, while older versions may expose different entry points. Pin a compatible, security-patched version; record the version and GenAI semantic convention version in the report.

Explicitly disable sensitive content collection in ordinary instrumentation (for example, `include_content=False` where supported). Verify the actual emitted spans; this setting is not itself a security boundary. Do not enable verbose SDK/HTTP logging or automatically capture HTTP headers, URLs containing credentials, bodies, prompts, tool arguments, results or exception messages.

Reuse standard GenAI conventions where supported:

| Information | Example convention / source |
|---|---|
| Provider and requested model | `gen_ai.provider.name`, `gen_ai.request.model` |
| Model actually used | `gen_ai.response.model` |
| Input/output tokens | `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` |
| Cache usage, if returned | Version-specific GenAI cache usage attributes |
| Tool name / call correlation | `gen_ai.tool.name`, `gen_ai.tool.call.id` |
| Request and tool timing | Span start/end timestamps |
| Failures | Safe status and error classification |

Content attributes such as `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions` and `gen_ai.tool.call.result` may be useful for debugging, but they are sensitive, version-dependent and not a complete wire-level audit. Do not rely on them for the outbound payload inspector or export them by default.

### KubeScryer-specific instrumentation

Use stable, documented attribute names. Illustrative additions:

```text
kubescryer.projection.enabled
kubescryer.resource.kind
kubescryer.resource.count
kubescryer.payload.original_bytes
kubescryer.payload.projected_bytes
kubescryer.projection.selected_field_count
kubescryer.projection.blocked_field_count
kubescryer.schema.cache_hit
kubescryer.policy.decision
kubescryer.inference.request_body_bytes
kubescryer.inference.attempt
kubescryer.ui.first_visualisation_ms
```

Use safe bounded types and enumerations; do not put arbitrary resource names, dynamic field paths, selectors, cluster endpoints or user queries into exported attributes or metric labels. Avoid high-cardinality metric labels such as run IDs. Record counts, timings, success/failure and policy decisions rather than raw content. Richer local-only details can be considered separately under explicit policy.

Instrument the existing run lifecycle, MCP retrieval, projection/schema discovery if present, each model request, retry and the existing stream lifecycle. Measure time to first useful visualisation at the renderer where practical; distinguish it from first token or first server event. Trace parallel tool calls without inventing an execution order.

## 5. Evidence of what was supplied to inference

Investigate two levels of visibility:

| Level | Evidence | Limitation |
|---|---|---|
| Semantic request | Messages/tools as represented by the agent framework immediately before provider conversion | May differ from provider serialisation, merged messages, caching directives or retries |
| Provider transport boundary | Actual serialised application request body observed immediately before submission to the inference endpoint | Does not establish provider receipt, internal processing, retention or downstream forwarding |

Prefer a supported provider SDK/client injection point or transport wrapper over monkey-patching SDK internals. For the first implementation support the provider actually used by KubeScryer (for example Anthropic via Pydantic AI); do not assume every provider shares one HTTP implementation. Document the capture boundary and supported routes. A second provider is an optional compatibility test, not a requirement for this spike.

At the latest practical boundary before transmission:

- Associate each actual request attempt with the correct run and model-request span, including automatic SDK retries and fallback attempts where observable. Record destination safely (scheme/host/port only, no credentials or query string), requested model, attempt, timestamp, content byte count and outcome.
- With explicit opt-in, capture the serialised JSON request body in memory. Do not capture authorisation headers, cookies, API keys, kubeconfig, TLS material or unrelated traffic. Never capture entire HTTP exchanges by default. Do not alter the body or consume a streaming request/response in a way that changes behaviour.
- Display the captured original body, optionally pretty-printed with an explicit label. If application-level secrets are present, redact them before display/storage and label the result as redacted. If a body exceeds limits, is not observable or has been partially retained, mark the capture as partial/unavailable rather than silently showing a reconstruction as exact.
- Capture all model-bound content, not just the latest tool result: system instructions, user messages, model history, tool definitions and tool results as applicable. Do not show hidden provider-side reasoning or imply visibility into provider-side tool execution.
- Differentiate prepared, attempted, response received, failed, cancelled and unknown outcomes. A captured body is evidence of what the client prepared/submitted, not proof of receipt. If a transport cannot be inspected, show its coverage gap clearly.

No inference request should be blocked merely because optional inspection fails; report the gap and do not make an unsupported transparency claim. Existing outbound security policy must still fail closed independently of telemetry availability.

## 6. Data minimisation and accounting

If Spike 6 is implemented, instrument its existing sanitisation/projection boundary. Otherwise instrument the current model-facing tool result boundary and use synthetic fixtures to exercise the projection metrics contract. Do not wait for or reimplement Spike 6 to complete the core transparency spike.

Use clearly defined counters rather than treating all payload sizes as interchangeable:

| Counter | Definition |
|---|---|
| Retrieved bytes | UTF-8 size of the local tool result before reduction, using a documented serialisation (not necessarily Kubernetes network bytes) |
| Projected bytes | Size of the corresponding model-facing result after policy, limits and projection, using the same serialisation basis |
| Reduction | `1 - projected_bytes / retrieved_bytes` for comparable pairs; unavailable if the denominator is zero |
| Total submitted request bytes | Sum of measured request-body bytes across observed outbound attempts, including repeated history and request framing |
| Cluster content included in requests | Only report an exact total if provenance/attribution can actually be established; otherwise show a separately labelled estimate or unavailable |
| Input/output tokens | Provider-reported usage where available, with cached tokens and failed/unknown attempts handled explicitly |
| Estimated cost | Usage × configured provider/model rates, distinguishing cache and other billed categories where supported; not an invoice |

Show both per-call and per-investigation totals. Do not claim that 95% projection reduction means 95% lower total inference traffic, because repeated messages, prompts and tool schemas also contribute. Do not double-count parent/child spans or treat absent usage as zero. Track retries separately and label incomplete totals.

Pricing is optional for this spike: if implemented, document the rate source, currency and effective date. Do not introduce a pricing service dependency. Historical runs should retain the rate used for any recorded estimate.

## 7. Minimal user-facing inspector

Add an expandable inspector or drawer to each investigation, outside the generated OpenUI content. It is deterministic application chrome, not an agent-generated visualisation. Inspecting an answer must not cause a new model call.

Illustrative layout (synthetic values, not performance results):

```text
Investigation inspector                         Completed
Provider: Anthropic     Model: configured model
Duration: 8.4s          First useful visual: 3.2s
Model requests: 3       Tool calls: 2
Input: 4,218 tokens     Output: 610 tokens

Execution
  Model request #1                     1.2s
  MCP list resources                   0.6s
    Local projection                   0.02s
  Model request #2                     2.1s
  MCP get metrics                      0.4s
  Model request #3 / UI stream          4.1s

Data minimisation
  Local tool result bytes              186.4 KB
  Reduced tool result bytes             8.2 KB
  Tool result reduction                 95.6%
  Total submitted request-body bytes    [measured separately]

Inference requests
  #1  [metadata] [view captured body]
  #2  [metadata] [view captured body]
  #3  [metadata] [view captured body]
  Content capture: enabled for this investigation
  Storage: local memory only; expires at ...
  [Clear captured content]
```

For an in-progress investigation, show available metadata without blocking the visual response. At minimum support completion-time trace display; live updates are desirable if the current streaming/event architecture supports them simply.

When request capture was off, display "Content not captured" rather than an empty payload. Let users enable capture for a subsequent run; warn that rerunning retrieves fresh data and incurs inference usage. Display the configured inference destination and that hosted inference sends information off-machine. Render request text as inert escaped JSON/text, never HTML or executable OpenUI. Avoid automatically copying, downloading or sending captured content to another system.

## 8. Privacy and local retention

The inspector is a debugging/transparency feature, not a DLP system or a guarantee that the data sent was safe. The outbound policy from Spike 6 (and existing policy with Spike 6 off) remains responsible for minimisation. Captured requests can contain sensitive permitted values, user-entered content and model-generated text.

- Store opt-in payloads only in bounded process memory; use configurable limits (proposed: 1 MiB per body, 16 MiB total, 15-minute TTL after run completion). Mark over-limit data explicitly; evict expired records, support clear-per-run/all, clear on opt-out/context change and shutdown, and never write bodies to SQLite, files, browser storage or normal conversation history as a consequence of inspection. Ordinary existing conversation persistence is separate and must remain subject to its own policy.
- Scope access to the owning local session and investigation. Preserve loopback binding, authentication/origin checks and existing run isolation; use no-store responses for sensitive inspector routes. Do not include payloads in broadcast SSE events or global telemetry endpoints. Clearing memory is best effort, not a secure-erasure guarantee against OS paging or crash dumps.
- Export only allowlisted, content-free metadata. Check spans, events, logs, metrics, status descriptions, resource attributes and automatic HTTP/MCP instrumentation, including errors, retries and cancellations. Avoid untrusted URLs and exception text. Validate the exact data seen by a mock OTLP receiver. Do not enable an unfiltered parallel exporter, console logging or remote crash reporting.
- Ensure capture does not inadvertently expose raw local tool results, secrets that were blocked by projection, or request credentials. The inspector should reflect the boundary **after** outbound policy, not capture data before it.
- Test dependencies against published security advisories. Pydantic AI has had advisories involving content leakage in exception events and retry prompts even with content capture disabled (see references). Do not assume configuration alone is sufficient; use a verified patched version and an independent export allowlist.

## 9. Experiment plan

Use a disposable cluster or frozen synthetic MCP fixtures with planted distinct canary values. No actual production secrets, customer data or credentials. Use a local fake inference endpoint or capturing test transport that receives the real serialised request body; configure fake API credentials. Add a local mock OTLP collector/receiver to inspect what would be exported. Run a real provider smoke test only with synthetic data if useful.

### Test matrix

| Scenario | Expected evidence |
|---|---|
| Feature flag off | Existing agent and streaming behaviour unchanged; no new inspector collection/export |
| Flag on, content capture off | Trace metadata and usage visible; no captured request body anywhere in new telemetry/storage |
| Content capture explicitly on | Each supported request attempt correlates to run and trace; body matches mock receiver (subject to labelled limits/redaction) |
| Multi-tool and multi-turn investigation | Repeated history included in captured requests; no double-counted usage or attribution |
| Spike 6 off/on | Comparable raw/reduced byte metrics; blocked canary absent from inference and telemetry; permitted canary present in inference when deliberately requested |
| Provider retry, HTTP error, cancellation | Attempts and outcome visible where observable; no leaked exception text; no fabricated completeness |
| Oversized request / capture failure | Capture flagged as truncated/unavailable, memory bounded, streaming unaffected |
| OTLP export on/off | Only allowlisted metadata reaches mock receiver when enabled; no external export when disabled |
| Concurrent runs / different contexts | Correct isolation; no wrong-run body display; context change and clearing invalidate captured data |
| Reload, restart, expiry | Local metadata behaves as documented; opt-in bodies not persisted and are no longer available after expiry/restart |

Plant distinct canaries in raw denied resource fields, permitted projected fields, user prompts, tool arguments, model responses, fake authentication headers and exceptions/retry prompts. Verify absence/presence as appropriate across model requests, inspector responses, OTLP payloads, log output, SQLite and browser persistence. A permitted canary may appear in an explicitly captured body, but must not appear in external telemetry. Include validation errors and unsupported provider routes.

Benchmark the same frozen scenario with inspector off, metadata only and metadata + content capture; keep model, data and question constant. Measure total run latency, time to first useful UI, CPU/memory overhead, byte counters and output correctness. Prefer repeated paired runs (at least 10 per mode against a deterministic local endpoint); report real-provider latency separately because it is noisy. Record sampling/drop limits and any missing spans. Do not introduce an extra LLM call to support observability.

## 10. Proposed acceptance criteria

These are experimental targets, not achieved results.

| Criterion | Pass target |
|---|---|
| Trace correlation | All expected model and MCP calls in supported fixture scenarios attributable to the correct run, including observed retries |
| Request fidelity | Every fully captured supported request body matches the fake receiver's body (or documented deterministic redaction); all partial/unsupported cases explicitly marked |
| Usage and size accuracy | Match independent fixture counts and provider-reported usage where present; no misleading totals for missing usage |
| Privacy | Zero forbidden canary leakage into model requests, inspector, exported telemetry or new persistent storage; zero content leakage into metadata-only telemetry |
| Local inspection | No external telemetry service required; no additional inference requests |
| Export isolation | Mock collector receives only approved metadata; no export by default |
| Retention | Configured limits enforced; clear/expiry/restart behaviour verified; cross-run access denied |
| Performance | No more than 10% median increase in time to first useful visualisation and total run time in controlled benchmark, excluding unrelated provider variability; document absolute overhead |
| Compatibility | Existing questions, streaming, replay and flag-off behaviour remain intact; projection mode independent |

Security and fidelity failures are blockers for enabling content capture or external export. Performance targets are decision criteria, not reasons to conceal failed runs. If exact capture proves impractical for a provider, retain semantic inspection only with a prominent limitation; do not market it as exact outbound evidence.

## 11. Deliverables and decision gate

- Small working implementation behind the feature flag with a minimal local inspector.
- Architecture notes identifying instrumentation hooks, provider capture boundary, supported providers, configuration, retention and export policy.
- Automated tests using synthetic fixtures, mock inference and mock OTLP receiver; include negative cases, exception paths and regression tests.
- Benchmark report with baseline/metadata/content modes and Spike 6 comparison where available; include raw counts, failure cases and limitations, without sensitive payloads.
- Screenshots of the inspector using synthetic data and example sanitised trace metadata.
- Recommendation: ship metadata-only by default, retain full capture as opt-in, revise the transport approach, or defer; separately decide whether OTLP export is ready.

Do not turn this into a full observability platform: no custom collector, distributed trace backend, mandatory SaaS service, ongoing monitoring or production compliance certification. No new agent tooling or cluster write permissions are needed. The objective is a small, credible transparency feature that makes KubeScryer's local-first design observable and helps evaluate the data minimisation work.

## 12. Starting references

Verify against the versions installed in the repository; SDK APIs and GenAI conventions evolve. These references establish the available mechanisms, not that this specific integration has been tested.

- [Pydantic AI — Instrumentation](https://pydantic.dev/docs/ai/capabilities/instrumentation/)
- [Pydantic AI — Instrumented models and InstrumentationSettings](https://pydantic.dev/docs/ai/api/models/instrumented/)
- [OpenTelemetry — GenAI semantic conventions and sensitive content guidance](https://github.com/open-telemetry/semantic-conventions-genai/tree/main/docs)
- [OpenTelemetry — GenAI attribute registry](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/)
- [OpenTelemetry Python — Span processors and exporters](https://opentelemetry-python.readthedocs.io/en/latest/sdk/trace.export.html)
- [Pydantic AI advisory — exception event content leakage](https://github.com/advisories/GHSA-4x9p-g9wm-8q7f)
- [Pydantic AI advisory — retry prompt content leakage](https://advisories.gitlab.com/pypi/pydantic-ai/CVE-2026-107293/)
- Related local design: `kubescryer-spike-6-schema-aware-field-selection.md`.

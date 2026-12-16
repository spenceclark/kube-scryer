# KubeScryer — Spike 6: Schema-aware field selection

**Status:** Proposed experimental feature  
**Date:** 16 December 2026  
**Related:** KubeScryer design and initial technical spikes; particularly Spike 4 (Kubernetes MCP tool quality, scope and data shape).

## 1. Question and hypothesis

Can the agent request only the Kubernetes resource fields needed to answer a question, with field discovery driven by the connected cluster's actual API schemas and extraction performed deterministically on the local machine?

The hypothesis is that this will substantially reduce model input tokens, repeated tool-result context, inference cost and unnecessary disclosure of cluster data, without reducing answer correctness or materially worsening time to first useful visualisation.

This is an experiment in **runtime tool-result minimisation**, not a reusable query language, generated dashboard system, or separate LLM summarisation service. Preserve the existing ask → fetch → analyse → stream UI approach. Do not require a second inference call purely to compress JSON.

## 2. Integration and feature flag

Inspect the existing implementation before making changes. Reuse its MCP client, tool registration, scope enforcement, streaming transport and telemetry. Do not fork the upstream MCP server or redesign the application for this spike.

Introduce a backend-controlled experimental flag, initially off (suggested setting: `KUBESCRYER_SCHEMA_FIELD_SELECTION=false`). Match the project's existing configuration conventions if different.

| Mode | Behaviour |
|---|---|
| Off | Existing tool contracts and existing bounded/sanitised results; baseline for comparisons. |
| On | Resource discovery and field description tools become available; supported resource retrieval tools accept explicit field projections. Model-facing outputs are projected locally. |

Bind the mode to each run; record it in run metadata and telemetry. If the agent's tool contracts change, start a new investigation when switching modes rather than silently reinterpreting old history. No need to build a settings UI unless existing infrastructure makes this trivial.

Existing safety rules apply in both modes. The flag must never enable raw Secrets, bypass RBAC or disable redaction and size limits. Existing historical responses should replay as before, without new inference.

## 3. Proposed data flow

```text
Question → primary agent
              │
              ├── discover_resource_types (if needed)
              ├── describe_resource_fields (if needed)
              │             └── local cached OpenAPI/discovery metadata
              │
              └── list/get_resources + requested field paths
                            │
                     validate scope, resource and paths
                            │
                     existing Kubernetes MCP retrieval
                            │
                     local decode / normalise / project / enforce policy
                            │
                     bounded, compact result → primary agent → OpenUI stream
```

Do not send the full raw MCP resource response to the primary model, a secondary model or remote telemetry in projection mode. Fetching a whole resource from Kubernetes locally is acceptable: the objective is to reduce what crosses the inference boundary, not necessarily the Kubernetes API response size.

Prefer wrapping the existing MCP toolset or registering narrow replacement tools for list/get. Ensure the agent cannot call an unprojected version of those same tools as a bypass. Inspect the actual installed Pydantic AI and MCP versions to choose the extension point; the contracts below are illustrative, not mandated SDK APIs.

## 4. Cluster schema discovery

Use the Kubernetes Discovery API for available resource types, served versions, scope and supported verbs. Use `/openapi/v3` and its advertised group/version document URLs for field schemas. Fetch schema documents lazily; do not put the entire OpenAPI catalogue into the prompt.

- Resolve resource identity by group, version and kind/resource (GVK/GVR), not kind alone. Respect namespaced versus cluster-scoped resources and current run scope.
- Resolve OpenAPI references and nested object/array definitions with recursion and size limits. Treat descriptions as untrusted text; exclude examples/defaults and bound description lengths. Never follow arbitrary external `$ref` URLs.
- Cache locally by cluster identity and group/version, using advertised schema URL/hash where available. Invalidate on context change, schema revision or configurable expiry. Re-discover on a missing type or stale-field error; do not reuse a cache from another cluster.
- Discover CRDs from the same APIs, without requiring bespoke integrations or permission to list every CRD object. Support a structural CRD in the test fixture.
- Discovery is not authorisation: an advertised resource can still be forbidden. Report access failures explicitly; do not broaden privileges to make discovery work.
- If the installed MCP server does not expose suitable discovery/schema endpoints, use a narrowly scoped, authenticated Kubernetes API client with the same identity and fixed context as the existing retrieval path. No unrestricted proxy or shell tool. Document any additional discovery permissions needed.

Arbitrary map keys (labels, annotations) and preserved-unknown CRD subtrees cannot always be enumerated from OpenAPI. Return their schema nature explicitly. Optionally inspect a bounded local fixture/resource sample and return permitted field names and types only, never arbitrary values. Dynamic keys can themselves be sensitive: use an allowlist or deny discovery for restricted maps. If this is not practical, clearly mark such paths unsupported rather than leaking an entire subtree.

## 5. Model-facing tool contracts

Adapt names to the current implementation. Keep tool descriptions short. The main model can request known standard fields immediately; only discover the schema when uncertain, dealing with custom resources or recovering from a validation error.

### `discover_resource_types(query?, group?)`

Return a bounded list of matching resource types: group, version, kind, plural resource name, namespaced flag and supported read operations. Support pagination or an explicit narrowing hint if large. Apply policy filters before exposing types.

### `describe_resource_fields(resource_type, path?, depth?)`

Return compact child-field descriptions under a requested path, not entire schemas. Each entry should include path, type, optionality if known and a concise description where useful. Mark arrays, maps and unknown/preserved subtrees. Indicate whether results are truncated and how to explore further.

Example for `apps/v1 Deployment`, path `status` (illustrative):

```json
{
  "resource_type": {"apiVersion":"apps/v1", "kind":"Deployment"},
  "fields": [
    {"path":"status.readyReplicas", "type":"integer", "optional":true},
    {"path":"status.availableReplicas", "type":"integer", "optional":true},
    {"path":"status.conditions[]", "type":"object[]", "optional":true}
  ]
}
```

### `list_resources(resource_type, fields, namespace?, label_selector?, field_selector?)`

Apply the same projection mechanism to a single-resource get operation. Reuse existing selection arguments where supported. Namespace and context are authorised by the backend, not by the model. Kubernetes field selectors filter **objects**, not returned columns; do not confuse them with this local projection.

Example request:

```json
{
  "resource_type": {"apiVersion":"apps/v1", "kind":"Deployment"},
  "fields": ["spec.replicas", "status.readyReplicas", "status.availableReplicas"]
}
```

Always include permitted resource identity (`apiVersion`, `kind`, `metadata.name`, namespace for namespaced objects), and observation/provenance information in the response envelope. Include UID or ownership information only when required and permitted. Identity fields are subject to the same outbound privacy policy.

Use a minimal, bounded path syntax: dot-separated property names with explicit array traversal (`spec.containers[].image`), plus exact map-key access if needed (e.g. `metadata.labels["app.kubernetes.io/name"]`). No recursive wildcards, arbitrary JSONPath/JMESPath expressions, executable code, general-purpose transformations or user-defined filters in this spike. Do not allow entire sensitive subtrees through a parent selection.

Example nested paths to test together:

```text
spec.containers[].name
spec.containers[].resources.requests.cpu
spec.containers[].resources.requests.memory
```

Preserve association between values within each container. Do not flatten independent arrays and then zip them by position. Keep the projected object structure initially; column/row encoding is an optional separate measurement for flat inventories, not required for success.

Example response (illustrative):

```json
{
  "resource_type": {"apiVersion":"apps/v1", "kind":"Deployment"},
  "observed_at":"2026-12-16T01:00:00Z",
  "requested_fields":["spec.replicas","status.readyReplicas","status.availableReplicas"],
  "returned_count":2,
  "complete":true,
  "items":[
    {"apiVersion":"apps/v1","kind":"Deployment","metadata":{"name":"api","namespace":"demo"},"spec":{"replicas":3},"status":{"readyReplicas":3,"availableReplicas":3}},
    {"apiVersion":"apps/v1","kind":"Deployment","metadata":{"name":"worker","namespace":"demo"},"spec":{"replicas":4},"status":{"readyReplicas":1}}
  ]
}
```

`availableReplicas` is absent on the second item: it has not been fabricated or automatically replaced by zero. Preserve explicit nulls, false, zero, empty arrays and missing values distinctly. Where Kubernetes defines a semantic default or omission convention, interpret it deliberately in a separately tested normalisation step; do not silently invent defaults in the projector.

## 6. Validation, failure handling and data policy

The projector is deterministic Python code operating on decoded structured data. Use actual structured MCP content where available; otherwise decode recognised JSON/YAML envelopes safely. Do not use a model to parse or rewrite tool results. An unsupported text result should be reported as such; do not automatically forward it in full.

- Validate resource identity and paths against cached schema and policy before retrieval when possible. Cap number of paths, path depth, array expansion, rows and result bytes/tokens.
- Invalid path: return a compact actionable error and offer discovery of the relevant parent. Distinguish a field not in the schema from a valid optional field absent on an individual object.
- Missing/inaccessible schema: return an explicit limitation and allow bounded, policy-approved local shape discovery if implemented; otherwise fail safely. No silent raw-result fallback.
- Forbidden field: reject or omit with an explicit reason. Apply policy recursively to selected parents, nested arrays and dynamic maps. Maintain an explicit baseline allow/deny policy independently of schema validity.
- Block Secret resources, credentials, ConfigMap contents, literal environment variable values and other restricted payloads in the experimental path. Exclude raw logs/events messages from the projection experiment unless an existing separately approved policy applies. CRD payloads can contain arbitrary sensitive data: default to a conservative field policy and allow explicit fixture-approved paths for testing.
- Preserve pagination/completeness, warnings, forbidden scope, observation time and errors. If a row or field cap is reached, say so; do not imply a complete inventory or calculate full-cluster totals from an incomplete subset.
- A later request can ask for additional permitted fields. A fresh retrieval is sufficient for the spike; if a short-lived local snapshot is used, bind it to run, scope and timestamp and cap its memory/lifetime. Never persist raw snapshots by default.
- Keep raw data out of agent history, UI tool-event payloads, exception messages, persistent evidence and exported traces. Apply the outbound policy to schema metadata and model request history as well as tool responses. Use a capturing test transport with synthetic canaries to verify actual requests, not just a projector unit test.

Field selection is data minimisation, not proof that the remaining information is non-sensitive. Hosted inference still receives requested values and may retain them according to provider policy.

## 7. Experiment design

Use a disposable kind/k3d cluster or frozen synthetic MCP fixtures for repeatable comparisons. Include actual API discovery and retrieval for at least one standard resource and one CRD. Do not send real customer or production cluster data externally.

Test three modes if practical:

| Mode | Purpose |
|---|---|
| A — flag off | Current sanitised/bounded MCP baseline. |
| B — flag on, agent-selected fields | Main experiment, including discovery and retry overhead. |
| C — fixed minimal resource projections (optional) | Simple alternative to establish whether agent-driven selection justifies complexity. |

Keep provider, model, sampling configuration, UI component prompt, fixture data and questions constant. Run independent fresh conversations (suggested 3 repetitions per question per mode); include a separate multi-turn test. Record cold and warm schema cache behaviour. If live cluster state changes, use frozen tool response replay for the paired cost/correctness comparisons and report live integration separately. Do not silently omit failed or expensive runs.

### Representative question set

| Question | Coverage / independent oracle |
|---|---|
| Which deployments have fewer available replicas than desired? | Standard scalar fields; known replica counts, including scaled-to-zero and omitted status. |
| Show the container images and versions in each namespace. | Nested arrays; multi-container pods with different image values. |
| Rank containers by restart count. | Status arrays; missing status and correct pod/container association. |
| Compare CPU and memory requests by namespace. | Multiple nested paths; Kubernetes quantity parsing and independent deterministic totals. |
| Which services have no ready endpoints? | Cross-resource join of Services and EndpointSlices, namespace/label relationships and readiness semantics. |
| Show certificates expiring within 30 days, grouped by issuer. | Structural CRD with dates and issuer fields; use a synthetic Certificate-like CRD if cert-manager is not installed. Freeze reference time. |
| Show a custom resource's newly introduced status field. | Schema refresh, unfamiliar fields and no bespoke kind integration. |
| Show unhealthy workloads, images and then resource requests. | Multi-part streaming response; compare time to first useful visual. |
| Follow up: which nodes host those pods? | Retrieve additional fields; ensure later context remains compact. |

Establish expected answers independently from fixture manifests, direct Kubernetes API output or `kubectl` plus a small deterministic reference script. Check final rendered OpenUI values and resource identities, not just whether the requested fields were valid.

### Negative and edge-case tests

- Typo, unknown type, same kind in two API groups, stale schema after CRD update, absent schema or forbidden discovery.
- Nested arrays, empty arrays, explicit null, omitted fields, zero and false, exact label keys containing dots/slashes, unknown CRD subtree.
- Restricted namespace/context, Secrets retrieval, selecting a parent containing a forbidden value, malicious field paths, oversized results, failed MCP decode and partial pagination.
- Seed synthetic credential canaries in disallowed fields, annotations, CRD payloads and tool errors; confirm none appear in captured model requests, persisted records or trace exports. Test raw-tool bypass attempts and injection-like text in descriptions/values.
- Flag-off regression: existing questions, follow-ups, streaming and replay continue to work; security behaviour is unchanged.

## 8. Metrics and proposed decision criteria

Capture per run and per model request:

- Raw local tool result bytes; actual projected bytes; selected paths and resource counts (sanitised); discovery calls/cache hit rate; retries and errors.
- Provider-reported input/output tokens, including schema discovery responses, repeated context, cache reads/writes where exposed and all retries. Distinguish provider-reported counts from local estimates; avoid logging actual sensitive payloads.
- Estimated total inference cost using the actual configured model prices at test time, including caching and output charges; local projection CPU time, discovery/API latency, time to first useful visual and total completion time.
- Correctness against oracle, completeness, valid rendering and recoverability when selection omits needed fields.
- Actual cluster-derived payload bytes sent externally, including schema metadata and repeated history (report measurement methodology; do not imply bytes are unique values).

Proposed targets, to validate rather than assume:

| Criterion | Target |
|---|---|
| Correctness | No incorrect extracted values or cross-resource associations in deterministic tests; end-to-end answer correctness at least matches baseline on the agreed question set. Any material regression investigated. |
| Data boundary | Zero forbidden canary values in any outbound request or persisted/exported artefact; no unrestricted fallback or scope bypass. |
| Reduction | At least 70% median reduction in model-facing resource-result bytes on verbose inventory cases; at least 30% median reduction in total input tokens across the representative question set (including discovery/retries). Report cases where reduction is negligible or negative. |
| Latency | Warm-cache median time to first useful visual no more than 20% worse than baseline; separately report cold-cache and p95/individual outliers. |
| CRD support | At least one unfamiliar structural CRD answered correctly using discovered schema, with no hardcoded field mapping. |
| Integration | Existing streaming and follow-up behaviour remains intact with flag on; flag off behaves as before. |

These are provisional engineering thresholds, not claims about current performance. With small samples, report raw timings and medians rather than overstating statistical significance. Privacy/correctness failures are hard no-go conditions; cost and latency trade-offs can justify a narrower rollout or an additional experiment.

## 9. Scope boundaries

No secondary LLM compressor in the primary experiment. No arbitrary query language, aggregation DSL, generated Python, persistent query plans, new dashboard runtime, Prometheus integration, full schema browser or replacement MCP server. Field projection reduces fields per object, not the number of objects; use existing pagination/limits and report horizontal-volume limitations. Local aggregation and dataset references for large clusters are possible later spikes, not prerequisites here.

## 10. Deliverables

1. Runnable feature-flagged implementation and documented configuration; minimal changes to existing app.
2. Deterministic projection, schema-cache and security-policy tests; repeatable disposable-cluster/fixture setup and independent expected-answer oracle.
3. Evaluation runner and machine-readable results (CSV or JSON), with paired baseline/projection comparisons, model versions, exact dependencies, cost assumptions and run commands.
4. Short README recording pass/partial/fail per criterion, sanitised examples of before/after tool results, cold/warm timings, unsupported schema cases and open risks.
5. Recommendation: retain experimental flag, promote to default, restrict to supported resource types, or abandon in favour of simpler fixed projections. If appropriate, identify the smallest subsequent spike for row filtering/aggregation.

## References

- [Kubernetes API — discovery and OpenAPI](https://kubernetes.io/docs/concepts/overview/kubernetes-api/)
- [Kubernetes API concepts](https://kubernetes.io/docs/reference/using-api/api-concepts/)
- [CRD structural schemas and preserved unknown fields](https://kubernetes.io/docs/tasks/extend-kubernetes/custom-resources/custom-resource-definitions/)
- [Kubernetes field selectors](https://kubernetes.io/docs/concepts/overview/working-with-objects/field-selectors/)
- [Kubernetes MCP server](https://github.com/containers/kubernetes-mcp-server)
- [Pydantic AI](https://ai.pydantic.dev/) — inspect the installed version's toolset/MCP extension points before choosing an integration mechanism.

The Kubernetes discovery and schema mechanisms are documented; the actual KubeScryer integration, MCP response forms, permissions, performance and model behaviour remain to be established by the spike.

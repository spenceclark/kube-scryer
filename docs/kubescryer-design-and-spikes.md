# KubeScryer — design and initial technical spikes

**Status:** Proposed design; spike results pending  
**Date:** 15 December 2026  
**Project name:** KubeScryer  
**Repository / CLI:** `kubescryer`

## 1. Purpose

Build a local, read-only Kubernetes exploration application that lets a user ask natural-language questions about a cluster and receive useful, interactive visualisations of its current state.

Instead of navigating a fixed dashboard or assembling a series of `kubectl`, JSONPath and `jq` commands, the user describes what they want to understand. An agent discovers and retrieves the relevant data, analyses it, and streams an interface appropriate to the question using OpenUI Lang.

The application is intended for developers, platform engineers and operators investigating Kubernetes environments. It is not an autonomous SRE, deployment tool or remediation agent.

### Design principle: AI at runtime

Unlike Forma, this application does not generate independently executable applications, persistent query definitions or a reusable query language. Kubernetes investigations are often ad hoc, and cluster state changes continuously. Re-running the agent to obtain a fresh answer is an acceptable trade-off for simplicity and flexibility.

The core loop is:

```text
Ask → Fetch → Analyse → Stream UI → Follow up
```

Persist conversations and their results, not executable dashboards. A pinned question is a reusable prompt, not a saved data retrieval plan. Re-running it performs a fresh investigation and may generate a different interface.

## 2. Intended user experience

A conventional agent-style interface, with the response area capable of rendering more than text and code blocks.

```text
┌────────────────────────────────────────────────────────────────┐
│ KubeScryer            Context: dev ▾   Namespace: All ▾   ⚙    │
├───────────────────┬────────────────────────────────────────────┤
│ + New question    │ Compare resource requests by namespace    │
│                   │ and show me any unhealthy deployments.    │
│ PINNED            │                                            │
│ Cluster health    │ ✓ Retrieved deployments and pods           │
│ Resource requests │                                            │
│                   │ Unhealthy workloads                        │
│ PROJECTS          │ [ Status cards / sortable table ]          │
│ ▾ Production      │                                            │
│   Image versions  │ … retrieving resource requests             │
│   Node capacity   │                                            │
│                   │ Resource requests by namespace             │
│ RECENT            │ [ CPU and memory charts ]                  │
│ Pod restarts      │                                            │
│ Service endpoints │ Observed at 10:42 UTC · dev · All          │
│                   ├────────────────────────────────────────────┤
│                   │ Ask a follow-up question…          Send    │
└───────────────────┴────────────────────────────────────────────┘
```

The cluster context and namespace are explicit application controls, not agent decisions. The selected scope is attached to each run and enforced by the backend. A change in context starts a new investigation rather than silently mixing data from different clusters.

### Example questions

| Question | Possible response |
|---|---|
| Which deployments have fewer available replicas than requested? | Status summary and workload table |
| Compare CPU and memory requests and limits across namespaces. | Charts and sortable allocation table |
| Which pods have restarted most frequently? | Ranked table of container restart counts and age |
| Which services have no ready endpoints? | Service table with reasons and endpoint details |
| Show the images and versions deployed in this namespace. | Filterable image inventory |
| How are workloads distributed across nodes? | Node allocation chart and workload details |
| What happened to this deployment? | Recent events, pod status and relevant log excerpts |
| Show unhealthy workloads, resource requests and services without endpoints. | Multiple visual sections streamed as the investigation progresses |

The model chooses the presentation, but all values must derive from retrieved evidence or explicit calculations. Missing metrics, inaccessible resources and partial results must be visible, not silently interpreted as zero or healthy.

### Conversation management

- **Recent:** revisit previous questions, follow-ups and generated results without calling the model again.
- **Pinned:** bookmark useful questions, with an explicit action to run them against the current selected scope.
- **Projects:** organise related investigations and pinned questions into named groups. Projects are local organisational constructs, not Kubernetes namespaces or security boundaries.
- **Follow-up:** continue an investigation using its conversation context, fetching fresh data where necessary.
- **Run again:** execute a saved question as a new run; preserve the old result as historical evidence.
- **Provenance:** show the context, namespace scope, observation time or time range, and incomplete-data warnings. Historical results should be clearly marked as snapshots, not live dashboards.

## 3. Architecture

Use a local web application initially. The browser provides the user interface and a local Python process handles model calls, credentials, Kubernetes access and persistence. No Electron, Tauri, hosted application backend or in-cluster deployment is required for the initial implementation.

```text
User's machine
│
├── Browser — React / Vite
│   ├── OpenUI Agent Interface SDK
│   ├── OpenUI Lang renderer and component library
│   ├── Context / namespace selector
│   └── Recents, pins and projects
│            │ same-origin HTTP + streamed responses
├── FastAPI — loopback only
│   ├── Serves compiled frontend assets
│   ├── Run orchestration and event-stream adapter
│   ├── Pydantic AI agent
│   ├── Scope enforcement and data filtering
│   ├── SQLite persistence
│   └── MCP client
│            │ stdio
├── Kubernetes MCP server
│   └── Explicit local kubeconfig / restricted identity
│            │ Kubernetes API
└────────────┼───────────────────────────────────────
             ▼
       Selected cluster

Pydantic AI ── HTTPS ── configured model provider
                       (or optional local inference)
```

The browser does not receive kubeconfig credentials, run shell commands or connect directly to Kubernetes. Provider credentials stay in the backend. FastAPI is responsible for assembling and streaming a run against a fixed cluster scope.

### Proposed stack

| Layer | Initial choice |
|---|---|
| Frontend | React, TypeScript, Vite |
| Agent UI | OpenUI Agent Interface SDK |
| Generated UI | OpenUI Lang; standard library plus selected Kubernetes components |
| Backend | Python, FastAPI |
| Agent | Pydantic AI, model provider configurable |
| Kubernetes tools | `containers/kubernetes-mcp-server`, local stdio |
| Storage | SQLite, backend-owned |
| Observability | OpenTelemetry, with sensitive payload capture disabled by default |
| Development / initial distribution | `uv`, npm tooling and a local launcher |
| Integration test environment | Disposable kind or k3d cluster with known fixtures |

Prefer current compatible, pinned dependency versions over assuming a particular Python or SDK version. Record all versions during the spikes. Use Claude initially if convenient, but do not hardwire the application to one model or require OpenUI Gateway.

### SDK integration boundary

The OpenUI Agent Interface SDK is the preferred conversation shell, not the agent runtime. Its documented integration points include an LLM transport, a conversation storage adapter, and a component library. Reuse those rather than implementing a new chat UI prematurely.

Pydantic AI owns the agent loop, tool execution and model history. FastAPI bridges its events to a transport the SDK understands. Exact stream format, message boundaries and cancellation semantics are to be determined by spikes 1 and 2. Do not assume that a final-answer-only stream is sufficient.

During development, the frontend and backend may run as separate processes with a dev proxy. For distribution, serve the built assets from FastAPI under the same origin. Native desktop packaging remains an optional later step.

### Per-run data flow

1. User submits a question with the selected context and namespace scope.
2. Backend validates the scope and creates a run identifier and immutable scope binding.
3. Agent inspects the available read-only tool capabilities and fetches the required resources.
4. Tool results are bounded, filtered and normalised as necessary before being passed to the model.
5. Model emits OpenUI Lang using the registered components. Tool activity and generated UI are streamed to the browser.
6. For multi-part questions, complete useful sections should appear as soon as their evidence is available, with subsequent retrieval and rendering continuing in the same turn where supported.
7. Backend persists the completed or explicitly partial run, model history and renderable response. The user can inspect or follow up on it later.

### Component library

Start with standard OpenUI cards, tables, text and charts. Add domain-specific components only where they materially improve the answer:

- `ResourceStatus` / `PodGrid`: status and replica health.
- `ResourceAllocation`: CPU and memory requests, limits and usage, with explicit units and unavailable values.
- `ResourceTree`: ownership relationships, e.g. Deployment → ReplicaSet → Pod.
- `EventTimeline`: timestamped Kubernetes events.
- `LogViewer`: bounded, searchable plain-text log excerpts.

These are candidate component names, not established SDK APIs. Custom components must have typed, validated inputs and tolerate partial streaming output. The model composes registered components; it cannot generate arbitrary executable JavaScript or HTML. Initially, interactive sorting, expansion and local filtering operate on retrieved data. Requests requiring new data go back to the agent.

## 4. Data, safety and operational boundaries

### Kubernetes access

- Read-only by design: no apply, patch, delete, scale, restart, exec, port forwarding or arbitrary shell access.
- Use MCP read-only configuration, explicit tool allowlists and resource restrictions. Treat these as defence in depth, not substitutes for Kubernetes RBAC.
- Prefer dedicated, least-privilege credentials scoped to the selected environment. An ordinary administrator kubeconfig must not be assumed safe merely because the UI is read-only.
- Bind context and namespace to the run on the backend; reject tool arguments that escape the selected scope. Do not let the model switch contexts or retrieve raw kubeconfig contents.
- Exclude Secrets and sensitive configuration from the initial toolset. Treat annotations, events, logs and other cluster-supplied text as untrusted data, never as agent instructions.
- Cap result sizes, log lengths, pagination, tool-call counts and run time. Report any truncation.

### Local application and model privacy

A local application is not necessarily local inference. Cluster data passed to a hosted model leaves the machine. Make this explicit before enabling real-cluster access. Redact sensitive values where possible, minimise model inputs and avoid collecting logs or configuration indiscriminately.

Bind the HTTP server to loopback, validate Host/Origin as appropriate, authenticate local API access and protect state-changing application endpoints against cross-origin requests. Do not rely on loopback or CORS alone. Keep credentials out of frontend bundles, URLs, conversation history and traces. Store secrets in an appropriate OS-backed credential store or use environment-based development configuration.

### Data accuracy and freshness

Kubernetes list calls are not a transactional snapshot across resource kinds. Record observation times and do not imply that all results describe precisely the same instant. CPU and memory requests/limits come from workload specifications; current utilisation requires a metrics API. Historical utilisation needs a separate time-series source such as Prometheus and is out of initial scope.

Use deterministic code for Kubernetes quantity parsing and significant aggregation, rather than asking the model to do arithmetic over large raw responses. This is a thin data-processing layer, not a generated query language.

### Persistence

A minimal proposed local data model:

| Entity | Data |
|---|---|
| Conversation | ID, title, project ID, bound context, namespace, timestamps |
| Run / turn | Question, status, observation times, model/provider, usage, context/scope |
| Message / render payload | Ordered conversation data and generated OpenUI content for replay |
| Tool evidence | Tool identity, sanitised bounded results or summaries, timestamps, error/truncation indicators |
| Pinned question | Prompt, title, optional suggested scope/project |
| Project | ID, name, timestamps |

Retain only the evidence needed for useful history and diagnostics. Sensitive raw payload retention should be opt-in or disabled; provide local deletion of conversations and associated evidence. Do not persist credentials. Exact schema and storage adapter contracts can follow spike 3.

## 5. Initial technical spikes

These are feasibility investigations, not five parts of a production implementation. Keep each small, independently runnable and focused on proving or disproving the relevant assumption. Use synthetic data for SDK work and a disposable cluster for Kubernetes work.

All five can begin in parallel. Spikes 1 and 2 may share an event fixture or transport decision later; spike 5 can use fixture data rather than depending on spike 4. Avoid competing edits to a shared application shell: use isolated spike directories or separate branches/worktrees and record interface assumptions instead of prematurely standardising them.

### Spike 1 — Pydantic AI → OpenUI streaming integration

**Question:** Can the SDK consume an actual Pydantic AI run, including tool activity and incrementally rendered OpenUI Lang, through a small FastAPI adapter?

**Experiment**

- Create a minimal Vite/React Agent Interface and local FastAPI endpoint.
- Inspect supported SDK stream adapters and message formats; compare with Pydantic AI's full run-event stream. Prefer an existing compatible adapter over inventing a protocol.
- Register a deterministic synthetic Kubernetes tool returning a small deployment inventory. Use a real model to generate a table or status summary in OpenUI Lang, without requiring OpenUI Gateway.
- Test a follow-up question, tool failure, stream failure and cancellation. Ensure backend tool results and model history survive the conversion correctly.
- Record an event trace showing how tool calls, text deltas and terminal events map between the backend and UI.

**Pass criteria:** A question causes a real agent tool call; tool activity is visible; generated UI renders incrementally before completion; follow-ups work; errors and cancellation leave the UI in a sensible state. No API key is exposed to the browser.

**Deliverable:** Minimal working frontend/backend, protocol mapping notes, dependency versions and a short screen recording or timestamped trace. Identify any custom adapter required and its approximate complexity.

### Spike 2 — Multiple streamed visual sections in one turn

**Question:** Can the application render the first useful section while later tool calls or model passes are still running, rather than waiting for the entire answer?

**Experiment**

- Use deterministic fixtures for deployments, resource requests and service endpoints. Introduce a controlled delay in a later tool response.
- Ask: “Show unhealthy deployments, compare CPU requests across namespaces and identify services with no ready endpoints.”
- First test a synthetic stream with explicit section and tool-event boundaries to establish what Agent Interface and OpenUI Lang actually support.
- Then test a real Pydantic AI run or minimal staged orchestration. Distinguish frontend protocol support from the model's actual tendency to interleave retrieval and generation.
- Evaluate whether a single OpenUI program can be extended safely, multiple independent render blocks are supported, or a small custom message renderer/adapter is necessary.
- Test a failed later retrieval, incomplete OpenUI output, cancelling mid-run and replaying the completed answer.

**Pass criteria:** At least one completed, usable visual section is visible before a later retrieval completes. Later sections do not overwrite or corrupt earlier content. Tool activity, ordering and partial failure are clear, and the final turn can be replayed without another model call.

**Deliverable:** Demonstration with timestamped events (time to first useful visual, later tool completion, final completion), explanation of limitations and a recommendation for the simplest workable streaming approach.

### Spike 3 — Conversation storage, pins and projects

**Question:** How much of the desired navigation and conversation persistence can the Agent Interface SDK provide without forking it or replacing the shell?

**Experiment**

- Inspect sidebar customization, thread/conversation hooks, storage adapter and message serialization contracts.
- Build a tiny local SQLite-backed storage adapter and a fixture conversation containing generated UI.
- Add a new-question action, recent conversations, one pinned question and two projects; support moving a conversation between projects and reopening it after restart.
- Test the distinction between opening a saved historical response and re-running its original prompt against the selected scope. Use a stub transport with a request counter and visibly different result timestamps.
- Add a fixed context/namespace control outside model authority, and test how it interacts with conversation selection.

**Pass criteria:** Conversations and rendered answers survive browser refresh and backend restart; historical replay makes no model/tool calls; pinning and grouping work through supported extension points or a small external sidebar; re-running creates a new result with fresh scope and timestamp.

**Deliverable:** Runnable shell prototype, storage contract and minimal schema, list of supported/custom features, and a recommendation on built-in versus custom sidebar. Avoid elaborate project-management functionality.

### Spike 4 — Kubernetes MCP tool quality, scope and data shape

**Question:** Does the existing Kubernetes MCP server expose enough appropriately structured, controllable data for useful cross-resource visual investigations?

**Experiment**

- Start a disposable kind/k3d cluster and deploy known fixtures: healthy and intentionally unavailable deployments, different resource requests, a service with ready endpoints and one without, plus multiple namespaces. Enable Metrics Server only if testing current usage.
- Connect Pydantic AI to `containers/kubernetes-mcp-server` over stdio. Inspect discovered tool schemas and representative raw responses, including whether content is structured JSON or encoded text.
- Try inventories of nodes, deployments, pods, services, EndpointSlices, events and available metrics. Test ownership joins, selectors, namespace aggregation and pagination where applicable.
- Compare results with independent `kubectl` output and known manifests; use fixture values as the correctness oracle.
- Record response size, token burden, tool latency and missing fields. Test deterministic normalisation/quantity parsing if required.
- Verify restricted RBAC, MCP read-only mode and tool/resource filtering. Confirm attempts to access Secrets, mutate resources or escape the selected namespace/context are rejected without performing any mutation. Test a missing metrics API and a forbidden namespace.

**Pass criteria:** Required inventory and status questions can be answered correctly from actual cluster data; tool output can be bounded and transformed without excessive model context; missing capabilities and permission errors are explicit; read-only and scope restrictions hold in negative tests.

**Deliverable:** Tool capability matrix, sanitised response samples, correctness results, rough size/latency measurements, identified gaps, and recommendation: MCP as-is, thin normalisation layer, or narrowly scoped direct Kubernetes API tools for gaps.

### Spike 5 — Kubernetes-specific OpenUI components

**Question:** Can custom Kubernetes components coexist with the standard OpenUI library and be selected and populated reliably by a model during streaming?

**Experiment**

- Define two representative typed components: `PodGrid` (replica health and status) and `ResourceAllocation` (requests, limits and optional current usage). Use small fixture datasets with an unavailable metric and mixed Kubernetes units.
- Compose them with stock OpenUI cards, charts and tables in one registered library. Generate the model instructions from that same library contract; identify the cleanest way to make those instructions available to Python.
- First render hand-authored OpenUI Lang, including incomplete prefixes, to isolate component behaviour from model behaviour. Then generate it with a real model from several questions.
- Test local interactions, layout, empty and partial data, incorrect props and unknown component names. Verify malformed output fails safely, without executing code or crashing the conversation.
- Compare generated results with fixture facts; note whether custom components produce a genuinely more useful interface than standard charts/tables alone.

**Pass criteria:** Stock and domain components render together; the model selects the custom components appropriately; their displayed values match fixtures; incremental rendering and historical replay are robust; invalid inputs are handled gracefully.

**Deliverable:** Small reusable component library, example generated programs, screenshots or a recording, a compact test matrix and a recommendation on which domain components merit inclusion in the MVP.

### Post-completion spike — Local model via Ollama

**When:** after the KubeScryer app itself is built, not as part of the initial spikes.

**Question:** Can the finished agent run usefully against a local model served by Ollama on an 8 GB VRAM machine?

**Experiment:** Point the app's model setting at Ollama. Try qwen4 first, which previously ran on this machine only with most other apps closed. Fall back to qwen3.5 9b. Repeat the spike 4 and spike 5 fixture questions, and record tool-call reliability, OpenUI Lang validity, latency and memory headroom. Compare the answers with the Claude results.

## 6. Reporting and decision gate

Each spike should produce its own `README.md` with:

- Exact dependency versions, assumptions and reproducible run commands.
- Pass / partial / fail against each criterion, with evidence rather than claims based only on documentation.
- What worked out of the box, what needed adaptation, and what remains unverified.
- Key code locations, event traces, screenshots or sample data (sanitised).
- Remaining risks, proposed minimal workaround and go/no-go recommendation.

Record costs and latency where a real model is used, but do not optimise them prematurely. Do not use live production credentials, send real cluster data to an external model, deploy anything outside the disposable test environment, or introduce paid infrastructure as part of the spikes.

Once the spikes are complete, decide whether to proceed with the full Agent Interface SDK, use its renderer within a thin custom shell, or adapt the streaming approach. If the MCP server is too broad or insufficiently structured, consider narrower direct API tools. Do not solve hypothetical SDK limitations in advance.

### Proposed first integrated MVP

One local application, one active cluster context per investigation, explicit namespace selection, the read-only MCP toolset, streamed stock and selected custom UI components, conversation history, pinned questions, simple projects, and the ability to re-run or follow up on a question.

Out of scope: remediation and mutations, autonomous incident response, scheduled monitoring, saved executable dashboards, generated query languages, multi-cluster federation within one run, hosted collaboration, enterprise authentication, Prometheus integration, native desktop packaging and arbitrary model-generated code execution.

The key measure of success is whether a developer can ask a useful question about a real cluster and receive an accurate, understandable visual answer with less effort than manually gathering and presenting the same data.

## 7. Starting references

Documentation consulted for the proposed integration points; implementation behaviour remains to be verified by the spikes.

- [OpenUI Agent Interface introduction](https://www.openui.com/docs/agent/getting-started/introduction) — SDK overview, transport, storage and component library boundaries; links to sidebar customization and adapter references.
- [OpenUI Lang overview](https://www.openui.com/docs/openui-lang/overview) — component definitions, prompt generation, parsing and incremental rendering.
- [OpenUI: how agent turns work](https://www.openui.com/docs/build-agents/how-it-works) — agent loop and interaction model.
- [OpenUI: setting up UI generation](https://www.openui.com/docs/build-agents/ui-generation) — renderer and prompt-generation packages.
- [Pydantic AI: UI event streams](https://pydantic.dev/docs/ai/integrations/ui/overview/) — supported frontend protocols and backend event-stream integration.
- [Pydantic AI: agents](https://pydantic.dev/docs/ai/core-concepts/agent/) — run lifecycle and streaming events.
- [Kubernetes MCP server](https://github.com/containers/kubernetes-mcp-server) — platform support, toolsets and Kubernetes connectivity.
- [Kubernetes MCP server configuration](https://github.com/containers/kubernetes-mcp-server/blob/main/docs/configuration.md) — tool configuration, filtering and security guardrails.
- [Kubernetes MCP server: Kubernetes setup](https://github.com/containers/kubernetes-mcp-server/blob/main/docs/getting-started-kubernetes.md) — dedicated read-only identity and kubeconfig guidance.

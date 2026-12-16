# Spike decision summary

**Decision: proceed to the MVP on the full OpenUI Agent Interface SDK, backed by Pydantic AI over AG-UI. Use the Kubernetes MCP server for reads, with a thin layer of our own typed tools.** The first five spikes are GO; spikes 6 and 7 came after the MVP. No spike needed a fork, a patch or a custom protocol.

This answers the design doc's section 6 gate. Of its three options (full SDK, renderer in a custom shell, or adapting the streaming), the full SDK won. Every customisation went through a supported slot, adapter or library extension.

## Verdicts

| # | Spike | Verdict | What it settles |
|---|---|---|---|
| 1 | Streaming | GO | AG-UI end to end. Pydantic AI `AGUIAdapter` talks to OpenUI's `fetchLLM` + `agUIAdapter()` unmodified, through a ~10-line endpoint. Answers render while they stream. |
| 2 | Multi-section answers | GO | One OpenUI program per section. A custom `ToolCallTimeline` slot. Parallel tool calls off. Tool failures returned as data, so a single failure doesn't end the run. |
| 3 | Storage and history | GO | Stock `AgentInterface` with only the sidebar replaced. `restStorage` over our own SQLite. Projects, pins and re-runs are app metadata beside the thread API. Reopening a thread replays it with no model call. |
| 4 | Kubernetes MCP server | GO, with a thin layer | `kubernetes-mcp-server` read-only, with Secrets denied, under a namespace-scoped RBAC identity. Claude answered 5/5 correctly. Gaps (requests and limits, EndpointSlice readiness, quantity maths, owners) need a few of our own tools. RBAC, not server config, is the real guardrail. |
| 5 | Kubernetes components | GO | `PodGrid` and `ResourceAllocation` extend the stock library. The prompt is generated from the same module (+1.9 kB). Claude 4/4 correct; 0 crashes across bad input and 2,166 stream prefixes; injected HTML stays inert. |
| 6 | [Schema-aware field selection](06-field-selection/README.md) (after the MVP; not the local-model spike below) | Keep as an experiment, off by default | The model can name the fields it needs, from the schemas the cluster publishes. Only Secret values are hidden, as in the rest of the app. Questions about custom resources used 60% and 25% fewer tokens. Overall it saved 25%, short of the 30% target, and answers were not at least as good as today's. The app's own typed tools stay. |
| 7 | [Inference inspector](07-inference-inspector/README.md) (after the MVP) | Ship, off by default | A panel shows the steps, sizes and tokens of each answer and, only for a question where the user asks, the exact request bodies. Adds less than 10 ms. All 26 requests of nine real questions through OpenRouter were shown exactly as sent; OpenAI's Responses API is unverified. OTLP export carries no content, and is ready for local collectors only. |

## Architecture this fixes for the MVP

- **Browser:** OpenUI `AgentInterface` plus extended `openuiChatLibrary`, custom Sidebar and ToolCallTimeline slots, and the KubeScryer style guide tokens.
- **Backend:** FastAPI + Pydantic AI (Python 3.14, uv). One AG-UI endpoint, thread REST API and SQLite.
- **Cluster access:** `kubernetes-mcp-server` over stdio, pinned to one kubeconfig and context per investigation, plus typed tools for:
  - requests and limits
  - readiness
  - owner lookups
  - quantity normalisation
  - per-namespace fan-out for "All namespaces"
- **Model:** Claude, configurable. Default `claude-sonnet-5` for now (see risk 1).

## Carry-forward risks and actions

1. **Claude 5.5 post-tool burst.** Sonnet and Opus 5.5 hold back the first ~2 kB of text after a tool result, so most answers appear all at once. Keep the model configurable, default to Sonnet 5, and re-test when the upstream issue moves.
2. **Token cost.** Each tool-loop turn re-sends ~14k prompt tokens, so answers used 48k–123k input tokens. Enable prompt caching from day one, and trim unused stock components from the prompt.
3. **Read-only identity.** It must come from Kubernetes RBAC, with a dedicated ServiceAccount and no Secret read. Spike 4 proved a context-escape is refused. Keep the real-context guard (never the user's current context by default).
4. **Prompt/library drift.** Generate the OpenUI prompt in the build, and fail when it is stale.
5. **Young dependencies.** OpenUI react-ui is 0.20 and react-lang is 1.3, and the slot APIs are 0.x. Pin versions, and keep our components and slots in our own folders.
6. **Silently partial cluster-wide lists (must fix in the MVP).** With a namespace-scoped identity, the MCP server answers an "all namespaces" call with only the default namespace's data and reports success. On the DOKS demo cluster Claude then said every deployment was available, in 5 of 5 runs, while 9 were not. The app must check access and fan out per namespace itself (spike 4 README).
7. **Custom sidebar gotcha.** It must call `useThreadList().loadThreads()` on mount.

## Still to verify

- **The access check and per-namespace fan-out** for risk 6. Spike 4 was re-run on the DOKS demo cluster and stays GO, but this fix is not built yet.
- **Custom components inside the full chat page.** They were tested in a bare `Renderer`. Spikes 1–3 covered the page itself.
- **Usage bars with a real metrics API.** The usage tools work on DOKS; the component has not been fed with them.
- **Mobile widths and the light theme.**
- **Post-completion local-model spike** (Ollama: qwen4, then qwen3.5 9b). This runs after the app is built, as the design doc records.

## Suggested MVP order

1. Merge spikes 1–3 into one app skeleton: AG-UI endpoint, AgentInterface, SQLite storage and custom sidebar.
2. Add cluster access: MCP server with a context and namespace picker, the RBAC setup script, and the typed gap tools.
3. Add PodGrid and ResourceAllocation, the generated-prompt build step and prompt caching.
4. Validate end to end on the DOKS demo cluster against the design doc's success measure. A developer should get an accurate visual answer faster than gathering it by hand.

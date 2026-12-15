# Spike 1: Pydantic AI → OpenUI streaming integration

**Question:** Can the OpenUI Agent Interface consume a real Pydantic AI run, including tool activity and incrementally rendered OpenUI Lang, through a small FastAPI adapter?

**Answer: yes, with no custom protocol.** Both sides already speak AG-UI. Pydantic AI's `AGUIAdapter.dispatch_request` on the server and OpenUI's `fetchLLM` + `agUIAdapter()` in the browser work together unmodified. The backend endpoint is about 10 lines. Incremental rendering works on models that stream text after a tool result. Claude Sonnet 5.5 and Opus 5.5 currently hold back the first ~2 kB of post-tool text and then send it in one burst (see Finding 1), so a typical one-section answer appears all at once.

**Recommendation: GO.** Use AG-UI end to end. Default to `claude-sonnet-5` (or `claude-haiku-5-5` where speed matters) until the 5.5 post-tool buffering is resolved.

## Versions

| Component | Version |
|---|---|
| Python | 3.14.7 (uv 0.12.13) |
| pydantic-ai-slim[ag-ui,anthropic,openai] | 2.81.0 |
| ag-ui-protocol | 1.0.0 |
| anthropic SDK | 2.21.0 |
| fastapi / uvicorn / starlette | 0.168.1 / 0.57.0 / 1.10.0 |
| Node / npm | 24.21.0 / 11.19.0 |
| @openuidev/react-ui, react-headless | 0.20.6 |
| @openuidev/react-lang, lang-core | 1.3.0 |
| @openuidev/cli | 0.6.5 |
| Vite | 8.4.4 |
| Models exercised | claude-sonnet-5-5, claude-opus-5-5, claude-haiku-5-5, claude-sonnet-5, claude-opus-5 (Anthropic API direct); gpt-5.2 for comparison |

## Run it

```powershell
# 1. Build the frontend once (FastAPI serves it same-origin)
cd spikes/01-streaming/web; npm install; npx vite build
# 2. Regenerate the system prompt from the component library (only when the library changes)
npx openui --no-telemetry generate src/library.ts --export library --prompt-options promptOptions -o ../server/openui_prompt.txt --no-interactive
# 3. Start the backend (reads ANTHROPIC_API_KEY from the user environment if needed)
cd ../server; $env:KS_MODEL='anthropic:claude-sonnet-5'; ./run-server.ps1
# open http://127.0.0.1:8001
```

Test knobs (environment variables): `KS_MODEL` (default `anthropic:claude-sonnet-5`), `KS_SLOW_SECONDS` (delay for namespace `slow`), `KS_FAIL_AFTER_EVENTS` (abort the HTTP stream after N SSE events). Namespace `broken` makes the tool fail softly (`ModelRetry` with a "Forbidden" message); namespace `crash` raises a hard `RuntimeError`.

For development with hot reload, run `npx vite` (port 5173, proxies `/api` to 8001). This has a caveat; see Finding 4.

## Key code

- [server/app.py](server/app.py): the agent, the synthetic `list_deployments` tool, the `/api/chat` endpoint (`AGUIAdapter.dispatch_request`) and a pass-through SSE tracer that writes `traces/trace-<runId>.jsonl`.
- [web/src/main.tsx](web/src/main.tsx): `AgentInterface` + `fetchLLM({ url: "/api/chat", streamAdapter: agUIAdapter() })`. That is the whole frontend integration.
- [web/src/library.ts](web/src/library.ts): the component library entry used both to render and to generate the prompt.
- [server/check_history.py](server/check_history.py): rebuilds a captured browser request body into Pydantic AI message history and shows the tool-call/return pairing.
- [server/stream_timing.py](server/stream_timing.py), [server/raw_anthropic_timing.py](server/raw_anthropic_timing.py): the streaming-cadence measurements behind Finding 1.

## Protocol mapping

`fetchLLM` POSTs `{ tools: [], context: [], threadId, runId, messages }`, which validates as an AG-UI `RunAgentInput` (state and forwardedProps are optional). Messages are AG-UI shaped, so the default `identityMessageFormat` is correct. No `body` overrides were needed.

| Pydantic AI event (server) | AG-UI SSE event | OpenUI client behaviour (`processStreamedMessage`) |
|---|---|---|
| run start | `RUN_STARTED` (with `protocolVersion: "1.0"`) | ignored |
| text part before a tool call | `TEXT_MESSAGE_START/END` (often empty) | no visible message (empty shells are never committed) |
| tool call part | `TOOL_CALL_START`, `TOOL_CALL_ARGS`…, `TOOL_CALL_END` | adds `toolCalls` to the assistant message; shows "Using list deployments" |
| tool return | `TOOL_CALL_RESULT` | creates a `role: "tool"` message; becomes "Used …" / "Behind the scenes" |
| thinking part | `REASONING_*` | ignored (falls through harmlessly) |
| text deltas | `TEXT_MESSAGE_CONTENT` | appended to `content`; `Renderer` re-parses OpenUI Lang on each animation frame |
| text after tool calls | new `TEXT_MESSAGE_START` | **starts a new assistant segment** (relevant to spike 2) |
| run end | `RUN_FINISHED` | stream closes, `isRunning=false` |
| agent exception | `RUN_ERROR` (message = raw exception text) | thrown, shown as "Something went wrong: <message>" |

## Results against the pass criteria

| Criterion | Result | Evidence |
|---|---|---|
| A question causes a real agent tool call | **Pass** | Server log: `tool.start list_deployments namespace=shop`, `tool.end rows=3`. Trace: `TOOL_CALL_START` at about 750 ms. |
| Tool activity is visible | **Pass** | "Using list deployments" while running, then "Used list deployments" or "Behind the scenes" (expandable). |
| Generated UI renders incrementally before completion | **Pass on claude-sonnet-5. Fail on Sonnet/Opus 5.5** (model/API behaviour, not integration) | `evidence/sonnet5-partial-t4s.jpg`: table half-filled (Status column incomplete), "Working". `evidence/sonnet5-complete-t5s.jpg`: callout and follow-ups appear. Trace `evidence/trace-sonnet5-happy-path.jsonl`: 78 text deltas spread from 1.9 s to 5.7 s. The 5.5 trace (`evidence/trace-sonnet55-burst.jsonl`): 131 deltas within 76 ms after about 6 s of silence. |
| Follow-ups work, and history survives conversion | **Pass** | `evidence/followup-request-body.json` carries user → assistant (`toolCalls`) → tool (`toolCallId` + JSON result) → assistant (OpenUI program) → user. `check_history.py` rebuilds it as `UserPromptPart` → `ToolCallPart(list_deployments, id=toolu_0115…)` → `ToolReturnPart(id=toolu_0115…, rows)` → `TextPart` → `UserPromptPart`, with every tool call matched by its return. The follow-up was answered correctly with no new tool call. |
| Tool failure leaves a sensible state | **Pass** | `ModelRetry("Forbidden…")` goes back to the model, which renders a warning callout naming the error (`evidence/tool-failure.jpg`). |
| Hard tool exception leaves a sensible state | **Pass, with a caveat** | Namespace `crash` raises `RuntimeError`. The run ends with `RUN_ERROR` at 1.2 s, and the UI shows "Something went wrong: Simulated tool crash: Kubernetes API connection reset" (`evidence/tool-crash-run-error.jpg`). A follow-up in the same thread then works, and the model even notes that the previous call failed. Caveat: the raw exception text reaches the browser, so production code should map exceptions to safe messages. |
| Stream failure leaves a sensible state | **Pass in same-origin mode. Fail under the Vite dev proxy** | Same-origin: the partial table is kept and "Something went wrong: network error" is shown, with the composer usable (`evidence/stream-failure-same-origin.jpg`). Under the Vite proxy the browser spins forever (see Finding 4). Backend not up shows "Request failed: 502". |
| Cancellation leaves a sensible state, and the backend stops | **Pass** | Stop pressed 4.7 s into an 8 s tool: server log `tool.cancelled`, `stream.cancelled events=9`, no `tool.end`. The UI goes idle and keeps the "Behind the scenes" stub. A follow-up after cancel works: the orphaned tool call is sent back (`evidence/after-cancel-request-body.json`) and Pydantic AI accepts it. |
| No API key exposed to the browser | **Pass** | The key exists only in the backend process environment. A grep of `web/dist` for key prefixes and env var names finds 0 matches. Requests go to same-origin `/api/chat` only. |

## Findings

1. **Claude Sonnet 5.5 and Opus 5.5 hold back text that follows a tool result, then send it in one burst.** This was measured directly against the Anthropic SDK with Pydantic AI removed (`raw_anthropic_timing.py`):

   | Model | Post-tool text | First → last delta |
   |---|---|---|
   | claude-sonnet-5-5 (default thinking / thinking off) | ~1.8 kB | **3 ms / 4 ms** after 5–7 s of silence |
   | claude-sonnet-5-5, long answer (`--long`) | 7.6 kB | 132 deltas (~2 kB) within 4 ms after 9.5 s of silence, then 402 deltas streamed normally over 14 s |
   | claude-opus-5-5 | ~1.9 kB | **3 ms** |
   | claude-sonnet-5 | 1.1 kB | 3.9 s (streams) |
   | claude-opus-5 | 3.5 kB | 15.4 s (streams) |
   | claude-haiku-5-5 (via agent, final answer part only) | — | 1.2–2.1 s (streams) |
   | gpt-5.2 (via agent) | — | 2.7 s (streams) |

   Text *before* a tool call and plain prompts with no tools stream normally on 5.5. The long-answer run confirms the shape: roughly the first 2 kB arrives in one burst, then streaming resumes. Most one-section OpenUI programs are under 2 kB, so they appear all at once. This matches two public reports found by web search (summaries only; I did not open the issue pages): [anthropic-sdk-python#1960](https://github.com/anthropics/anthropic-sdk-python/issues/1960) and [vercel/ai#23453](https://github.com/vercel/ai/issues/23453). No workaround is documented. Also note that on 5.5, `thinking: {"type": "disabled"}` is rejected; the API asks for `{"type": "between_tools"}`.

2. **The system prompt is large.** The generated prompt for `openuiChatLibrary` is 53.7 kB (about 13k tokens by character count; the API's own count is about 23k) and is sent on every model request. A measured tool-using turn on claude-sonnet-5 used **2 requests, 46,250 input tokens, 1,252 output tokens, 0 cache reads** (logged by the `on_complete` usage hook). Prompt caching and a trimmed library (spike 5) will matter for cost. The CLI generates it from the same library the browser renders, so drift is avoided by regenerating at build time. Python reads the text file, so there is no JS runtime in the backend.

3. **The prompt requires the whole answer to be OpenUI Lang** ("no markdown, no explanations"). That suits single-section answers. Spike 2 needs to check how this interacts with text that comes before or between tools, since each new text segment after a tool call becomes a separate assistant message.

4. **The Vite dev proxy hides backend stream failures.** When the backend aborts mid-stream, curl straight to uvicorn sees `exit 18 (partial transfer)` within 9 s. Through Vite's proxy, the connection hangs until the client gives up, so the UI spins indefinitely. This affects development only; same-origin serving (the planned distribution) behaves correctly. Server-side, prefer ending runs with `RUN_ERROR` rather than dropping the connection.

5. **A cancelled turn shows no "cancelled" marker.** The assistant stub stays as "Behind the scenes" with no explanation. This is a small UI addition, and AG-UI 1.0's `cancelled` outcome may help. Pydantic AI only sends it to clients that declare protocol 1.0, which `fetchLLM` does not.

6. **The OpenUI CLI sends telemetry by default.** Always pass `--no-telemetry`. The `lang-core` postinstall script was blocked by npm's install-scripts policy, and nothing needed it.

## Not verified

- Whether Anthropic prompt caching (not enabled here) removes most of the repeated system-prompt cost.
- A screen recording. Timestamped screenshots and JSONL traces stand in for it.

## Remaining risks

- Model choice is coupled to UX. On 5.5 models, a tool-using answer appears all at once after several seconds. Keep the model configurable and re-test when Anthropic responds to the issue.
- `@openuidev/*` is pre-1.0 (0.20.x) and moving fast. Pin exact versions.

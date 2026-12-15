# Spike 2: Multiple streamed visual sections in one turn

**Question:** Can the application render the first useful section while later tool calls or model passes are still running, rather than waiting for the whole answer?

**Answer: yes, with one small custom component and two backend settings.** The wire protocol already supports it: every text segment after a tool call becomes its own assistant message. However, **AgentInterface's stock rendering shows only the last segment of a turn as the answer.** Earlier segments are folded into the collapsed "Behind the scenes" list as "Thought it through", so the stock UI cannot show multiple sections. A ~25-line replacement for the supported `components.ToolCallTimeline` slot renders every segment as its own OpenUI block, in order.

On the model side, `claude-sonnet-5` with parallel tool calls **off** interleaved fetch → section → fetch → section in **3/3** runs. With parallel calls on, it did so in 2/5. `claude-sonnet-5-5` did it in 0/2.

**Recommendation: GO**, with these choices:
- One OpenUI program per section, each a separate assistant text segment. Do not try to grow a single program across tool calls; the client always starts a new message after a tool call.
- Use the custom `ToolCallTimeline` (`web/src/SectionTimeline.tsx`), rather than forking AgentInterface or building a custom shell.
- Set `parallel_tool_calls=False` and give explicit section-by-section instructions.
- Tools report "could not fetch" as data rather than raising, so one failed retrieval doesn't end the run.
- Strip `reasoning` messages before replaying a thread.

## Versions

Same stack as spike 1: Python 3.14.7, pydantic-ai-slim 2.81.0, ag-ui-protocol 1.0.0, @openuidev/react-ui and react-headless 0.20.6, react-lang 1.3.0, Vite 8.4.4. Models: claude-sonnet-5 (default) and claude-sonnet-5-5, Anthropic API direct. httpx is used only by `probe.py`.

## Run it

```powershell
cd spikes/02-multi-section/web; npm ci; npx vite build
cd ../server; ./run-server.ps1            # http://127.0.0.1:8002
```

| URL | What it shows |
|---|---|
| `/?mode=synthetic&variant=ok` | Scripted stream: two quick sections, an 8 s tool, then a third section |
| `…variant=fail` | The third retrieval fails and is reported as its own error section |
| `…variant=crash` | `RUN_ERROR` arrives after two sections |
| `…variant=truncated` | The third program stops mid-line |
| `/` | Real model run (`KS_MODEL`, default `anthropic:claude-sonnet-5`) |
| add `&timeline=stock` | AgentInterface's default timeline, for comparison |

Backend knobs: `KS_SLOW_SECONDS` (default 8), `KS_ENDPOINTS_MODE=ok|forbidden|crash`, `KS_PARALLEL_TOOLS=0|1` (default 0). `uv run python probe.py N` sends the three-part question N times and prints a timing summary per run. `GET /api/stats` counts model runs, synthetic runs and thread loads.

## Key code

- [web/src/SectionTimeline.tsx](web/src/SectionTimeline.tsx): the replacement timeline. Text steps render through `Renderer` with the same library; tool steps use the stock `TimelineEntry`.
- [server/synthetic.py](server/synthetic.py): the scripted AG-UI stream, built with `ag_ui.core` event classes. It also records the equivalent message list for replay.
- [server/app.py](server/app.py): section-by-section agent instructions, `parallel_tool_calls=False`, a tool that reports errors as data, the restStorage endpoints (JSON file), replay filtering, the tracer, and `on_complete` persistence through `AGUIAdapter.dump_messages(result.all_messages())`.
- [server/fixtures.py](server/fixtures.py): deployments, container requests in mixed units, and services, plus deterministic CPU and memory quantity parsing.

## How the pieces fit

1. **On the wire (AG-UI)**, sections are plain `TEXT_MESSAGE_*` segments between `TOOL_CALL_*` events. `processStreamedMessage` in react-headless starts a new assistant message whenever text arrives after a tool call, or when a new `TEXT_MESSAGE_START` id appears. Each section is therefore its own message.
2. **In the UI**, `groupIntoTurns` makes one turn out of a run of consecutive assistant and tool messages. `InterleavedTurn` then picks the last segment as the "answer" and passes every other segment to the timeline as `{type: "text"}` steps. The stock timeline collapses those as "Thought it through". `SectionTimeline` renders them as visual blocks instead. Earlier blocks render with `isStreaming={false}`; the live segment is still rendered by AgentInterface as the answer, so it streams incrementally.
3. **For replay**, the backend saves the AG-UI message list after each run (complete, error or partial) and serves it through `restStorage`. Reopening a thread calls `GET /api/threads/get/{id}` only.

## Results against the pass criteria

| Criterion | Result | Evidence |
|---|---|---|
| A complete, usable section is visible before a later retrieval completes | **Pass** | Synthetic (`evidence/trace-synthetic-ok.jsonl`): section 1 done at 0.8 s, section 2 at 1.6 s, slow tool result at 9.6 s, run finished at 10.1 s. `evidence/synthetic-ok-two-sections-before-slow-tool.jpg` was taken at about 4 s with "Using services without ready endpoints" still running. Real model (`evidence/trace-model-sonnet5.jsonl`, an early run with parallel calls still on): first section complete at 6.3 s, last tool result at 17.3 s, finished at 22.1 s (`evidence/model-third-tool-pending.jpg`). Over 3 probe runs (`evidence/probe-sonnet5-sequential-forbidden.jsonl`), the first section was done at 4.4–5.6 s and the last tool returned at 15.1–17.8 s. |
| Later sections don't overwrite or corrupt earlier ones | **Pass with the custom timeline. Fail with the stock UI.** | Stock: only the latest section is visible, and earlier ones disappear into "Behind the scenes" (`evidence/stock-timeline-hides-earlier-sections.jpg`). Custom: all three sections persist in order, and the final page text lists every value. |
| Tool activity, ordering and partial failure are clear | **Pass, with two cosmetic gaps** | Each section sits under its "Used …" tool row. A failed later retrieval (`variant=fail`, and a real model with `KS_ENDPOINTS_MODE=forbidden`) gives a third section with an error callout naming `endpointslices…forbidden`, while sections 1 and 2 stay intact. A crash (`variant=crash`) keeps both sections and adds "Something went wrong: Endpoint retrieval crashed" (`evidence/synthetic-crash-keeps-sections.jpg`). Gaps are listed under Findings 5 and 6. |
| The final turn can be replayed without another model call | **Pass** | After a backend restart, reopening the real-model thread showed `/api/stats` = `{"model_runs": 0, "message_loads": 1}`, with all three sections rendered in their original order. Synthetic replay showed the same (`evidence/replay-after-reload.jpg`). |
| Incomplete OpenUI output fails safely | **Pass (safe), but silent** | `variant=truncated` renders the parsable prefix: a table with only its first column and no error or marker (`evidence/synthetic-truncated-third-section.jpg`). |
| Cancelling mid-run | **Pass (state kept), cosmetic gap** | Stop during the slow third tool keeps sections 1 and 2. The backend saves the turn as `partial` (7 messages). The tool row stays on "Using…", and there's no "cancelled" marker (`evidence/synthetic-cancelled.jpg`). |

## Model behaviour (frontend support versus what the model actually does)

| Model, parallel tool calls | Runs | Interleaved (3 sections) | One combined program at the end |
|---|---|---|---|
| claude-sonnet-5, parallel **on** | 5 (3 probe, 1 browser, 1 curl) | 2 | 3 (all tools called up front, then one big program) |
| claude-sonnet-5, parallel **off** | 3 (probe) | **3** | 0 |
| claude-sonnet-5-5, parallel off | 2 | 0 | 2 (sequential tools, one program at about 17–19 s) |

Cost: an interleaved three-section turn on claude-sonnet-5 took **4 model requests and about 95k input tokens** (1.4k output), uncached. The ~13–23k-token OpenUI prompt is re-sent on every request. A 5.5 run took 4–5 requests and 94–118k input tokens.

## Findings

1. **The stock AgentInterface treats all but the last segment of a turn as "thoughts"** (`InterleavedTurn` → `ToolCallTimeline` steps). This is a UI decision, not a protocol limit. The `components.ToolCallTimeline` slot is a supported, typed extension point (`ToolCallTimelineComponent`, which receives `steps` and `activities`), so no fork is needed. Risk: we now depend on how `InterleavedTurn` splits steps, which is undocumented behaviour in a pre-1.0 package.
2. **Parallel tool calls defeat early sections.** With them on, Sonnet 5 usually fetched everything first and wrote one program. `parallel_tool_calls=False` (Pydantic AI `ModelSettings`) plus explicit instructions made interleaving reliable in this small sample. Instructions alone were not enough.
3. **Sonnet 5.5 did not interleave even with parallel calls off.** It fetched sequentially and wrote one program at the end. Combined with spike 1's post-tool burst, 5.5 is the weaker choice for this UX today.
4. **`reasoning` messages break replay order.** Pydantic AI's `dump_messages` includes `role: "reasoning"` entries. `groupIntoTurns` treats those as turn boundaries, which shifted section 2 below section 3's tool row on replay. Filtering `reasoning` from the messages sent to the UI fixes this; storage keeps them for model history. Live streaming is unaffected, because the client ignores `REASONING_*` events.
5. **Mid-run layout shift.** While a turn is live and the latest segment contains OpenUI syntax, AgentInterface renders it as the answer below the timeline. The next tool row therefore appears above the newest section until the turn ends, and then the order settles. This is cosmetic and could be fixed in `SectionTimeline` by also rendering the live segment, at the cost of duplicating AgentInterface's answer handling.
6. **Truncated programs and cancelled turns are silent.** The renderer shows what parsed, with no "incomplete" marker. The cancelled turn keeps a "Using…" row. Both need an explicit status, which can come from the saved turn status (`partial` / `error`). Spike 5 should look at renderer parse-error hooks.
7. **A raised tool exception ends the whole turn** (`RUN_ERROR`), losing the sections still to come. For multi-section answers, tools should return `{"error": …}` as data. The model then renders an error section and continues.
8. **The model once invented a tool named `root`.** Sonnet 5 emitted an OpenUI line as a tool call. Pydantic AI rejected it as an unknown tool, and the run recovered with three good sections. Watch for this as prompts grow.

## Not verified

- Behaviour beyond three sections, or with sections that each need more than one tool.
- Follow-up questions on a replayed thread whose stored history had `reasoning` messages removed (expected to work, as in spike 1, but not run).
- Whether prompt caching brings the ~95k-token turn cost down substantially.
- A screen recording. Timestamped traces, probe output and screenshots stand in for it.

## Recommendation for the simplest workable approach

Use stock AgentInterface plus `SectionTimeline`, one OpenUI program per section, sequential tool calls, and tool errors returned as data. Persist the AG-UI message list per turn with a status, and filter `reasoning` messages on replay. Don't build a custom message renderer or shell yet. Revisit only if `InterleavedTurn`'s step contract changes in a future @openuidev release.

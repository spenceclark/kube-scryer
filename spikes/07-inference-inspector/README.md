# Spike 7: inference transparency and OpenTelemetry

**Question:** Can KubeScryer show exactly what it sent to the model provider, and how it got there, without keeping or exporting cluster data that nobody asked it to, and without slowing answers down?

**Verdict: ship it, off by default.** The panel shows the steps, sizes and tokens of each answer. For a question where you ask for it, it also shows the exact request bodies, which stay in memory for 15 minutes. It adds less than 10 ms to a question. Export over OTLP works and carries no content, but it is ready for a local collector only.

The automated tests and the speed measurements use a fake provider. Nine real questions through DeepSeek on OpenRouter then confirmed the result: [all 26 requests were shown exactly as sent](#real-questions).

The plan is [docs/kubescryer-spike-7-inference-transparency-and-opentelemetry.md](../../docs/kubescryer-spike-7-inference-transparency-and-opentelemetry.md).

![The panel beside an answer, with steps and sizes](evidence/summary.png)

## Result per criterion

| Criterion | Target | Result | |
|---|---|---|---|
| Trace correlation | every model and tool call belongs to the right run, retries included | Yes, also with questions asked at the same time, retries, failures and cancellation | **Pass** |
| Request fidelity | captured body equals what the receiver got | Byte for byte on five routes: Anthropic, Google, OpenRouter (also for real), Ollama and an OpenAI-compatible endpoint. **OpenAI's own Responses API was not tested.** Cut, expired and unreadable bodies are marked | **Pass on the tested routes** |
| Usage and sizes | match independent counts; no misleading totals | Match. Totals of a failed or cut-off answer are shown as "at least" | **Pass** |
| Privacy | no planted secret anywhere; no content in metadata | None found in the provider's requests, the panel without a capture, the export, the log or the database. A first version did leak run ids to the provider (see [below](#what-the-tests-caught)) | **Pass, after a fix** |
| Local inspection | no outside service, no extra model request | None of either | **Pass** |
| Export isolation | only approved metadata; nothing by default | Yes, also when the standard `OTEL_*` variables are set, which are ignored | **Pass** |
| Retention | limits, clearing, expiry and restart | Enforced and tested | **Pass** |
| Performance | at most 10% slower at the median | 0.1–0.2% with realistic delays, 2–4% with none | **Pass** |
| Compatibility | off is unchanged; field selection independent | Request bodies and header names are identical with the setting on and off. With it off, nothing is collected | **Pass** |

## What it costs

The same question, 30 times per mode in random order, against a fake provider on this machine. All 180 measured answers were complete and identical.

| | Off | Numbers only | With content |
|---|---|---|---|
| **Delays like a fast hosted model** | | | |
| First useful data | 1,402 ms | 1,404 ms (+0.1%) | 1,404 ms (+0.1%) |
| Whole answer | 1,460 ms | 1,463 ms (+0.2%) | 1,463 ms (+0.2%) |
| Added to the whole answer, median of the pairs | | 3.6 ms | 6.3 ms |
| **No delays: only KubeScryer's own work** | | | |
| First useful data | 90 ms | 93 ms (+3.3%) | 92 ms (+2.1%) |
| Whole answer | 104 ms | 109 ms (+4.2%) | 109 ms (+4.1%) |
| CPU per question, mean | 95 ms | 106 ms | 102 ms |
| **Memory kept after 50 questions** | 0.5 MB | 1.6 MB | 7.2 MB, of which 5.6 MB captured content |

- Differences of a few milliseconds between the two inspector modes are noise: capturing cannot be faster than not capturing. An earlier run with 20 repeats gave 5 to 9 ms for the whole answer.
- "First useful data" here is when the first complete component reached the client. The app measures when it was drawn, in the browser.
- CPU includes the fakes and the client, which run in the same process.

The sizes are counted with Spike 6's field selection off and on. The scripted model makes a different second lookup in each, so this shows that both are counted, not which is better:

| | Field selection off | On |
|---|---|---|
| Read from the cluster | 25.2 kB | 48.4 kB |
| Given to the model | 6.0 kB (76% less) | 10.3 kB (79% less) |
| Sent in all three requests | 101.5 kB | 112.5 kB |

The last row is the useful surprise: **most of what is sent is not cluster data but instructions, tool descriptions and repeated history.**

## Real questions

Nine questions to DeepSeek V4.1 Flash through OpenRouter, about the demo cluster, with capture on. They cost 1.4 cents in all. A second recorder sat below the inspector, where the HTTP library takes over, so the two could be compared.

| | Result |
|---|---|
| Requests shown, against requests sent | 26 of 26, every body identical |
| Tokens, against OpenRouter's own counts | identical for every question: 256,381 in (184,704 from cache), 27,000 out |
| Lookups | 31, all in the right answer |
| Read from the cluster, and given to the model | 3.7 MB, 112 kB (97% less) |
| Sent in all requests | 989 kB, about 16% of it lookup results |
| Failures, retries, gaps | none, so those cases are tested with fakes only |

Two things only real use could show:

- **The destination is not the whole story.** The panel says `openrouter.ai`, but OpenRouter passed these nine questions to five companies: Doubleword, ModelRun, Relace, River and Together. One answer was split between two of them. The panel does not show this, though OpenRouter names the company in every answer.
- **An unknown number was shown as 0.** For lookups through the MCP server, such as logs, the trace said 0 objects. The count is now left out when it is not known. `real.json` was recorded before that fix.

The answers about the planted faults named the right causes, and the question with a false premise ("Why is checkoutservice down?") was corrected. I did not check the other answers against `kubectl`.

## How it works

Turn it on in Settings, under Experimental. An **Inspector** button then appears in the header.

![The exact content of a captured request](evidence/content.png)

| Part | What it does |
|---|---|
| `inspector/http.py` | Records each request at the HTTP client, after the provider's SDK has built it. This sees retries, and the body as it goes to the network |
| `inspector/spans.py` | Takes Pydantic AI's OpenTelemetry spans and builds new ones from a fixed list of keys, each with a check on its value |
| `inspector/lookup.py` | Counts what a lookup read and what it gave to the model |
| `inspector/records.py` | Holds it all in memory, with the limits |
| `inspector/routes.py` | Serves it to the app's own page, behind the same cookie and origin checks as everything else |

All of it is under `server/src/kubescryer`. The panel is `web/src/Inspector.tsx`.

**What is kept**

| | Numbers | Captured content |
|---|---|---|
| When | every question, while the setting is on | only the next question, when you tick the box |
| Where | memory | memory |
| Until | 50 answers, or KubeScryer stops | 15 minutes after the answer, or you clear it, switch clusters, delete the chat, turn the setting off or stop KubeScryer |
| Limits | 200 steps per answer | 1 MiB per request, 16 MiB in all |

Opening a chat that belongs to another cluster counts as switching clusters.

**What the copy leaves out.** Headers are never recorded. If KubeScryer's own provider or cluster token appears in a body, the copy shows `[redacted]`. Everything else is shown as sent, which is the point: if a value looks sensitive there, it was sent.

**Export.** Set `KS_OTLP_ENDPOINT` to the full address of a collector, such as `http://127.0.0.1:4318/v1/traces`. It is used only while the inspector is on. [evidence/trace.json](evidence/trace.json) is everything a collector received for one question, content captured. One lookup from it:

```
execute_tool list_resources
  kubescryer.resource.kind                     Pod
  kubescryer.resource.count                    40
  kubescryer.payload.original_bytes            24177
  kubescryer.payload.projected_bytes           5132
  kubescryer.projection.selected_field_count   1
  kubescryer.policy.decision                   allowed
```

Names of objects, namespaces and fields are never in it. A custom resource's kind is exported as `custom`, and a tool name the model made up as `other`.

## What the tests caught

- **Turning on tracing changed what the provider received.** The Anthropic SDK noticed the active trace and added `traceparent` and `baggage` headers to its requests, with the agent name, run id and conversation id. The app now turns that off, and a test compares request bodies and header names with the setting on and off.
- **The question box covered part of the panel.** Seen in the browser, and fixed.

## Not supported

- **Who answers behind a router.** See [above](#real-questions).
- **OpenAI's Responses API** goes through the same client, but nobody has compared its bodies yet.
- **Proof of receipt.** The panel shows what KubeScryer handed to the network, not what a provider or a proxy received, kept or passed on.
- **History.** Records do not survive a restart, and older chats have none.
- **Collectors that need a login.** The export sends no authentication headers.
- **Exact size before the MCP server.** That server shortens lists itself, so "read" is its output for those lookups.
- **Exact share of lookup results in a request.** It is an estimate, and labelled so. Answers in the chat history can hold cluster data too.

## Risks

1. **Captured content is sensitive.** Anyone who can use the open app can read it until it expires. A memory dump would hold it too.
2. **Pydantic AI's "no content" option has leaked before.** [GHSA-4x9p-g9wm-8q7f](https://github.com/advisories/GHSA-4x9p-g9wm-8q7f) was fixed in 2.44.0 and [CVE-2026-107293](https://advisories.gitlab.com/pypi/pydantic-ai/CVE-2026-107293/) in 2.27.1. The installed 2.81.0 is later than both. A third, GHSA-xv4x-g8mx-ch56 (MCP credentials in traces), was found too, but I did not check which version fixes it. The list of allowed keys does not rely on that option.
3. **The conventions are still moving.** After an upgrade, a renamed key disappears from the trace. It cannot leak, but a number can go missing.

## Recommendation

1. **Ship the numbers and the capture behind the one setting, off by default.** Keep content opt-in per question. The numbers alone are cheap enough to turn on for everyone later.
2. **Keep OTLP export for local collectors.** Before recommending a hosted one, add authentication and a notice in the panel that export is on.
3. **Show which company answered when OpenRouter is used**, and consider a setting that limits which ones may.
4. **Ask one question through OpenAI's own API** with capture on before relying on it there. Anthropic and Google have been checked with fakes only.

## Run it

None of these needs a cluster or costs money.

```bash
cd server && uv run pytest tests/test_inspector.py && cd ..
uv run --project server python spikes/07-inference-inspector/eval/bench.py      # about three minutes; writes evidence/bench.json
uv run --project server python spikes/07-inference-inspector/eval/trace.py      # writes evidence/trace.json
uv run --project server python spikes/07-inference-inspector/eval/serve.py 8877 # the app on made-up data, to look at
```

`eval/real.py` asks the real questions. It needs a cluster and a provider's token, and costs money.

| Piece | Version |
|---|---|
| Python | 3.14.7 (uv) |
| pydantic-ai-slim | 2.81.0, instrumentation format 5 |
| opentelemetry-sdk, opentelemetry-exporter-otlp-proto-common | 1.46.1 |
| GenAI semantic conventions | 1.37.0, as Pydantic AI's documentation names it. They now have their own repository, whose latest release is v0.1.0 |
| anthropic / openai / google-genai | 2.21.0 / 3.71.0 / 3.10.0 |

**Evidence** in [evidence/](evidence/): `bench.json` (every run), `trace.json` and screenshots, all with made-up data, and `real.json` (sizes, counts and verdicts of the real questions, without answers or content).

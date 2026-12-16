# Spike 6: schema-aware field selection

**Question:** Can the model ask for only the Kubernetes fields it needs, using the schemas the connected cluster publishes, so that less cluster data leaves the machine and answers cost less, without getting worse?

**Verdict: keep it as an experiment, off by default.** It never sends Secret values, and it looks better for custom resources (60% and 25% fewer tokens on the two questions). It is not ready to be the default: the token saving missed its target, and answers were not at least as good as today's. The app's own tools stay.

The plan is [docs/kubescryer-spike-6-schema-aware-field-selection.md](../../docs/kubescryer-spike-6-schema-aware-field-selection.md). Its extra privacy rules are out of date and were dropped (see [What is hidden](#what-is-hidden)). This is not the local-model (Ollama) spike, which is still to come.

## Result per criterion

"App today" is the setting off; "setting on" is the same app with field selection. Nine questions, three repetitions each.

| Criterion | Target | Result | |
|---|---|---|---|
| Extracted values | none wrong in deterministic tests | none wrong | **Pass** |
| Answers | at least as good as today | 21 of 27 correct as drawn, against 25 today. With 12 more runs each: 29 of 39 against 34. Most are drawing faults that both setups have (see below) | **Not met** |
| Data boundary | no Secret value in any request or stored record | None, in tests that look at the real requests, database, log and browser stream, and on a cluster where the identity may read Secrets | **Pass** |
| Result size | 70% smaller on verbose lists | 89–98% smaller than the raw objects, but 18% smaller than what the app sends today | **Partial** |
| Input tokens | 30% fewer | 25% fewer (median of the nine questions) | **Fail** |
| First useful visual | at most 20% slower | 31% sooner at the median (24.5 s to 17.0 s), but two answers drew nothing | **Pass at the median** |
| Custom resources | one unfamiliar kind, no mapping in code | Certificate and BackupPlan correct in 6 of 6 runs, including a field added while connected | **Pass** |
| Integration | streaming and follow-ups intact; off is unchanged | Streaming and follow-ups work as before; two follow-ups came out blank from a drawing fault (see [the wrong answers](#the-wrong-answers)). With the setting off, the prompt and tools were identical to before the change (snapshot test) | **Pass** |

With this few repetitions the figures are indicative. With the setting off, the same question varied up to nine-fold in tokens between repetitions.

### Why the savings are smaller than hoped

The plan compares against raw Kubernetes objects. The app never sends those lists: its own tools return compact rows, and its generic list is a short table. Two questions got more expensive:

| Question | Input tokens, today → on | Tool calls |
|---|---|---|
| Certificates expiring, by issuer | 158k → 63k (−60%) | 11 → 4 |
| Services with no ready endpoints | 182k → 87k (−52%) | 11 → 6 |
| Containers by restarts | 89k → 46k (−49%) | 4 → 2 |
| Follow-up: which nodes | 87k → 47k (−46%) | 3 → 1 |
| A newly added custom field | 81k → 60k (−25%) | 6 → 4 |
| CPU and memory by namespace | 119k → 98k (−17%) | 6 → 6 |
| Deployments short of replicas | 21.5k → 23.0k (+7%) | 1 → 1 |
| Images by namespace | 155k → 196k (+26%) | 9 → 11 |
| Unhealthy, then images, then requests | 115k → 151k (+31%) | 7 → 9 |

Some of these differences are chance. In "restarts" and the follow-up the model never used field selection, in any repetition, so those two savings are chance or a side effect of different tool descriptions. Without them the median saving would be 17%. Six more repetitions of the last question and its follow-up confirm how noisy this is: their differences, +31% and −46%, shrank to −1% and −4%. The certificates result has a cause: today the list has only names and ages, so the model fetches each object in turn. The extra tool definitions cost about 750 tokens per model request.

To test the idea without the app's own tools in the way, two more setups hid them. There, field selection cut result bytes by 39% and input tokens by 17% (medians of the nine questions; 39% fewer tokens in total), and correct answers were 24 of 27 against 23. **The app's own tools are at least as good**: with them and field selection off, the 27 runs cost $1.56 and used 2.8M tokens, against $1.91 and 2.9M for field selection alone. This is the plan's "mode C" comparison, and it says fixed tools should stay for common questions.

## Before and after

Asked about certificates in the namespace `shop` (synthetic data).

**Today.** The list gives names only:

```json
{"rows": [{"Name": "cart-tls", "Namespace": "shop", "Age": "13m"}, {"Name": "web-tls", "Namespace": "shop", "Age": "13m"}]}
```

so the model fetches each object, and all of it is sent:

```json
{"metadata": {"name": "web-tls", "uid": "18af66b5-…", "resourceVersion": "711", "…": "…"},
 "spec": {"dnsNames": ["web-tls.example.test"], "issuerRef": {"kind": "ClusterIssuer", "name": "public-ca"},
          "password": "CANARY-crd-password-web-tls", "secretName": "web-tls"},
 "status": {"notAfter": "2026-12-28T16:24:22Z", "revision": 0}}
```

**With the setting on**, one call with `fields: ["spec.issuerRef.name", "status.notAfter"]`:

```json
{"complete": true, "total": 2, "returned": 2, "items": [
  {"metadata": {"name": "cart-tls", "namespace": "shop"}, "spec": {"issuerRef": {"name": "public-ca"}}, "status": {"notAfter": "2027-03-01T16:24:22Z"}},
  {"metadata": {"name": "web-tls", "namespace": "shop"}, "spec": {"issuerRef": {"name": "public-ca"}}, "status": {"notAfter": "2026-12-28T16:24:22Z"}}]}
```

| Bytes sent for one list | Raw objects | Today's list | By field |
|---|---|---|---|
| 27 Deployments (replicas, images) | 133,469 | 5,163 | 4,522 |
| 38 Pods (phase, node) | 243,405 | 8,746 | 5,829 |
| 11 Services (type, selector) | 13,108 | 1,939 | 1,379 |
| 8 Certificates (expiry) | 11,169 | 552, without the expiry | 1,028 |

## The wrong answers

A program checked every drawn answer against `kubectl`. Because many failed answers held the right values, I then judged all of them a second time "as written", with two drawing faults repaired in every setup alike. That second check was added after seeing the results, so the first one is the headline. **The app has since been fixed and draws both kinds of answer**, so the second check is now what `run.py` does; the script that made it is in the history at `13be83d`.

| | Today | Setting on | Own tools hidden, off | Own tools hidden, on |
|---|---|---|---|---|
| Correct as drawn, full run | 25 of 27 | 21 of 27 | 23 of 27 | 24 of 27 |
| Correct as written, full run | 26 of 27 | 25 of 27 | 23 of 27 | 26 of 27 |
| Correct as drawn, 12 more runs | 9 of 12 | 8 of 12 | | |
| Correct as written, 12 more runs | 12 of 12 | 11 of 12 | | |

What went wrong in the first two columns, over 39 runs each:

| Cause | Today | Setting on |
|---|---|---|
| Later sections written as `root2`, `root3`, which the app did not draw | 4 | 5 |
| Blank answer, from an apostrophe in the sentence before the program | 0 | 2 |
| A table column written without its data | 0 | 2 |
| A tool call in the middle of a program, which cut it in two | 1 | 0 |
| A value left out: `checkout`'s 32Mi memory request | 0 | 1 |

- None of these came from a wrong value returned by field selection. The memory request was in the result of the app's own `workload_resources` tool; the model left it out and described the gap inaccurately.
- I found no way the setting would cause the drawing faults, but the sample is too small to rule it out: 10 failures against 5 could be chance.
- With the app's own tools hidden and field selection off, the totals question failed 3 of 3 times because the model ran out of lookups.

## Time

| | Cold | Warm |
|---|---|---|
| One field request (median of 5) | 93 ms | 33 ms |
| Today's generic list through the MCP server | | 143 ms |
| First useful visual, setting on | 17.6 s (9 runs that downloaded a schema) | 14.0 s (18 runs that did not) |

- Downloading a schema took at most 42 ms. The largest, `api/v1`, is 1.5 MB. Redacting and selecting took up to about 0.1 s for the largest lists. The cold and warm runs asked different questions, so the 3.6 s between them is mostly not the download.
- The 95th percentile for the first visual was 46 s today. With the setting on it falls on one of the two blank answers.

## How it works

- `KS_SCHEMA_FIELD_SELECTION=true` adds `discover_resource_types` and `describe_resource_fields`, and replaces `list_resources` and `get_resource` with versions that need a list of fields. There is no way back to a whole object.
- Paths are plain: `spec.containers[].image`, `metadata.labels["app.kubernetes.io/name"]`. Values stay inside their container, so nothing is matched up by position.
- The code is in `cluster/schema.py` (schemas and paths), `cluster/projection.py` (redaction and selection) and `field_tools.py` (the tools), under `server/src/kubescryer`.
- A chat keeps the setting it started with. Continuing it under the other setting is refused with a message; reading it still works.
- The read-only identity needed no new permissions.

## What is hidden

The same as in the rest of the app: **Kubernetes permissions decide what can be read, and only Secret values are hidden.**

- A Secret shows its name, type, keys and creation time. Its annotations are left out too, because they can hold a copy of the values.
- Everything else can be asked for: ConfigMap contents, environment values, annotations, and parts the schema does not describe.
- The app's usual best-effort redaction of credentials runs first, so no path can reach behind it.

The plan asked for more hiding than this, based on an old decision. The comparison ran with those stricter rules. They were then removed, and the tests and `probe.py` were run again, but **the model comparison was not repeated**. Its token figures should still hold, because the model asked for none of the fields that were hidden. The tool descriptions did not change.

**Where this departs from the plan**

- It reads through the app's own Kubernetes client, with the same identity and access checks, and not through the MCP server. The MCP server's lists are text tables with no fields and no sign of missing namespaces.
- `apiVersion` and `kind` appear once per result, not on every item.

## Not supported

- **Checking paths the schema does not describe** (`x-kubernetes-preserve-unknown-fields`): they are followed, but a typing mistake there cannot be told from a missing value. The result marks such paths.
- **Listing map keys:** `describe_resource_fields` says that something is a map, not which keys it has. Asking for the whole map shows them.
- **Filtering, grouping and totals:** selection makes each object smaller but not the list shorter. A list stops at 150 rows or 40,000 characters and says so.
- **Clusters that do not serve OpenAPI v3:** a clear error, with no fallback to whole objects.

## Risks

1. **Two ways an answer went missing, with or without this setting. Both are fixed** in `web/src/programs.ts`:
   - An unmatched quote in a sentence before the program (`ledger's pods…`) made the whole answer blank. Confirmed with the app's own renderer: without the apostrophe the same answer appeared, and adding "It's done." to a good answer blanked it.
   - A second program named `root2` was dropped.
   - Of the 132 recorded answers, the 13 affected ones now appear in full and the other 119 look exactly as before.
2. **A custom resource can hold a credential in an ordinary field.** A field called `password` is not a Secret, so it can be read, with or without this setting. The app's redaction does not catch it.
3. **Field selection is not anonymisation.** Requested values still go to the model provider.
4. **One model was tested.** Claude Sonnet 5 often repeated calls in every setup, which adds most of the noise.

## Recommendation

1. **Keep the setting, off by default, and keep the app's own tools.** Do not replace them with field selection.
2. **Fix the two drawing faults first.** Done; they hurt every setup and blurred the comparison.
3. **Smallest next spike: filter and count on the local machine.** Let a field request take a simple condition and a group-by count. "Images by namespace" and the totals question are expensive because of the number of rows, which selection cannot reduce. Then repeat this comparison; that is the point to reconsider the default.

## Run it

Everything runs on a free local cluster with synthetic data. The comparison calls the Anthropic API: about $7.50 for the full run, and $1.35 for the repeats.

```bash
bash spikes/06-field-selection/cluster/up.sh
uv run --project server python spikes/06-field-selection/cluster/manifests.py update | kubectl --kubeconfig spikes/06-field-selection/.local/admin.kubeconfig --context kind-kubescryer-spike6 apply -f -
uv run --project server python spikes/06-field-selection/eval/run.py --reps 3
# the repeats: --reps 6 --arms off on --only sections follow-up --out FILE
uv run --project server python spikes/06-field-selection/eval/compare.py spikes/06-field-selection/.local/results.json
bash spikes/06-field-selection/cluster/down.sh   # also deletes .local
```

`probe.py` measures sizes, times and refusals without a model. It applies the `update` step itself, so run it before that step. The deterministic tests are `server/tests/test_fields.py` and `test_outbound.py`.

| Piece | Version |
|---|---|
| Python | 3.14.7 (uv) |
| pydantic-ai-slim / anthropic / ag-ui-protocol | 2.81.0 / 2.21.0 / 1.0.0 |
| Model | `claude-sonnet-5`, prompt caching on |
| Prices used, per million tokens | $2 input, $10 output, $0.20 cache read, $2.50 cache write (from `genai-prices`, as the app reports them) |
| Kubernetes | kind, v1.34.11, two nodes |

The comparison ran on commit `2c6f2c7`, before the app could read usage history and before the stricter rules were removed.

**Evidence** in [evidence/](evidence/): `results.json` (108 runs with answers, calls, tokens and times), `repeats.json` (24 more runs of two questions), `comparison.json` and `comparison-generic.json` (paired figures), `probe.json` (sizes, times, refusals). `CANARY-…` values are planted fakes; `canaries_sent` in the results counts them under the plan's stricter rules, so everything it lists is in fact allowed; no Secret value is among them. Cluster bytes sent count every tool result each time it is sent again, so they are not unique bytes.

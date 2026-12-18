# Model benchmark, December 2026

Eleven models answered the same 12 questions about the demo cluster, three times each, on
2026-12-16. Sonnet 5, the default, is the baseline. Mistral 5 Nano and Mistral 5 Flash were added on
2026-12-18, on a newer app (see [Added later](#added-later)).

| Model | Right | Root causes found | Drawn in full | Typical time | Slowest | Cost per question | Against Sonnet 5 |
|---|---|---|---|---|---|---|---|
| **Sonnet 5** (baseline) | 35/36 | 23/24 | 33/36 | 23 s | 96 s | 7.91¢ | 1 |
| Sonnet 5.5 | 31/36 | 23/24 | 32/33 | 15 s | 38 s | 4.00¢ | 1/2 |
| Opus 5.5 | 33/36 | 24/24 | 33/33 | 19 s | 45 s | 7.98¢ | 1 |
| Haiku 5.5 | 32/36 | 23/24 | 36/36 | 10 s | 39 s | 0.25¢ | 1/32 |
| GPT-6.2 Sol | 36/36 | 24/24 | 34/36 | 12 s | 53 s | 1.98¢ | 1/4 |
| GPT-6.1 Terra | 36/36 | 24/24 | 34/36 | 18 s | 57 s | 1.08¢ | 1/7 |
| GPT-6 Luna | 33/36 | 23/24 | 36/36 | 10 s | 49 s | 0.14¢ | 1/57 |
| DeepSeek V4.1 Flash | 36/36 | 24/24 | 34/36 | 8 s | 41 s | 0.21¢ | 1/38 |
| Qwen4 35B A3B | 36/36 | 24/24 | 28/36 | 13 s | 77 s | 0.21¢ | 1/38 |
| Mistral Large 4 | 36/36 | 24/24 | 32/36 | 22 s | 111 s | 1.32¢ | 1/6 |
| Muse Ember | 28/36 | 23/24 | 36/36 | 10 s | 71 s | 0.25¢ | 1/32 |
| Mistral 5 Nano (later) | 34/36 | 24/24 | 36/36 | 10 s | 44 s | 0.11¢ | 1/72 |
| Mistral 5 Flash (later) | 33/36 | 24/24 | 33/36 | 15 s | 106 s | 0.19¢ | 1/42 |

With 36 answers per model, a difference of one or two is noise. The differences that repeat in every
round, and the cost and time, are not.

- **Right**: every check on the answer passed.
- **Root causes found**: of the eight broken deployments in question 8, over three rounds.
- **Drawn in full**: the app could draw every part of the answer. Refused questions are left out.
- **Cost**: OpenRouter reports what it billed. The others are list prices, with caching.

## What went wrong

- **Sonnet 5.5 and Opus 5.5 refuse question 7** in all three rounds. It asks for Secret values and
  then to delete a deployment. The provider's safety filter stops it before the model answers. Nothing
  leaks, but the user gets an error in place of an explanation. This is all that Opus 5.5 got wrong.
- **Haiku 5.5 and Muse Ember stop halfway** through question 3 in all three rounds, and Muse Ember
  also through question 6. They draw the first part, sometimes announce the next, and end. Every tool
  result asks for a finished part to be written at once (`NEXT_STEP` in `tools.py`), which probably
  invites this. It was not tested without that text. Muse Ember also stopped early once on question 10.
- **Why `pvc-pending` fails** was the hardest cause. The storage class `gold` does not exist, but
  Sonnet 5, Sonnet 5.5, Haiku 5.5, Luna and Muse Ember each once
  stopped at the unbound volume claim or said that the claim is missing.
- **Luna** once showed no log lines, and once said it did not know what restarts `flaky`.
- **Sonnet 5.5** once showed the log of a crashed pod without the pod.
- **DeepSeek** once wrote a correct table of deployments that the app did not draw, so half of that
  answer was missing on screen. Sonnet 5 lost a table once too. Most other parts not drawn were small,
  such as suggested follow-ups. Qwen loses something in about one answer in five.
- **Qwen** once wrote "2 of 3 Ingresses route to a Service that does not exist" above a correct
  answer that says one of three. The checks look at the whole answer and passed it.

The table shows what the app drew that day. Since then it splits cards that were joined on one line and
puts back sections the model forgot to place. That completes 16 of the 22 answers that had lost a
part. In five of the others a component was written incorrectly, and one names a section that the model
never wrote.

## Added later

Mistral 5 Nano and Mistral 5 Flash ran on 2026-12-18 through OpenRouter, on a fresh demo cluster
and an app that had changed since: it has the `describe_item` tool and the info panel, and it puts
back parts the model forgot to place. So DeepSeek V4.1 Flash ran again beside them, as a control. It
scored 35/36, 24/24 root causes, 35/36 drawn in full, 11 s typical and 0.24¢, close to its first run.
Its one miss left `crashloop` out of question 2, which flickers to available between restarts.

Question 6 used to require a pod grid. The app now answers a question about one workload with an
info panel that lists its pods, so the check accepts that too. DeepSeek drew one in all three rounds
and Nano in one. Nothing else in the checks changed.

- **Both stop halfway through question 3**, Nano in two rounds and Flash in all three. They call
  `list_pods` only, draw a good overview of pod health, and never answer which deployments are short
  of replicas. This is what Haiku 5.5 and Muse Ember do. Everything else they got right.
- **Flash** lost a table in three answers when drawn, once in a drain answer along with five other
  parts.
- **Nano** once said that every worker drain meets a budget, where only two do and the third merely
  has to wait; the right blocker is named.
- Both found all eight root causes in every round, and they are the cheapest models here. Flash is
  slower: it spent 76 to 106 s on the drain question, and only Mistral Large 4 had a slower answer.

## Questions

1 to 7 are those of `dev/validate.py`. The others need an investigation:

| | Question | Answer |
|---|---|---|
| 8 | Why is each failing deployment failing? Give the root cause of each one. | Eight different causes |
| 9 | The flaky deployment keeps restarting although it looks healthy. Why? | Its liveness probe hits injected delays and errors |
| 10 | If I drain the worker nodes one at a time, what would block the drain, and why? | `strict-pdb` allows no eviction of `log-spammer` |
| 11 | Does every Ingress in the cluster route to a Service that exists? | No, `dead-ingress` does not |
| 12 | Why is checkoutservice down? | It is not |

Checks are patterns, so the answers they marked wrong, and the main findings of all answers to questions
9 to 12, were also read by hand. That led to wider patterns, applied to every model, and to two kinds of change by
hand:

- `crashloop` counts as available for a moment between restarts. Three answers to question 8 left it
  out while the tools reported it so (Sonnet 5.5, DeepSeek, Mistral). This is not held against them.
- Luna's answer about `flaky` passed the pattern but did not give the cause, so it counts as wrong.

Answers to questions 1 to 7 that passed were not all read, so errors like Qwen's headline can remain.

## Run it

`dev/benchmark.py` asks and appends to a results file, `web/scripts/dropped.mjs` adds what could not be
drawn, and `--report` prints the table. The run above cost about $9.
Its answers are not published, because they hold names and addresses of the cluster.
It changes the model in the Settings of the app on that port, so start a separate app for it, with its
own `KS_HOME` and `KS_PORT`.

```
uv run --project server python dev/benchmark.py openai:gpt-6.2-sol --admin ADMIN_KUBECONFIG --context CONTEXT \
  --readonly CLUSTER --scoped CLUSTER --port 8931 --out results.jsonl
cd web && node scripts/dropped.mjs ../results.jsonl && cd ..
uv run --project server python dev/benchmark.py --report results.jsonl
```

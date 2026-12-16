# Demo video: coverage and shot list

Audited on 16 December 2026 against [web/src/library.ts](../web/src/library.ts), with DeepSeek V4.1 Flash through OpenRouter.

The message: **you know what you want to find out. You shouldn't need to know which dashboard to open.**

## The three questions

| | Question | Scope |
|---|---|---|
| A | Give me a visual overview of my cluster. Show workload health, resource allocation across namespaces, pod distribution across nodes and anything that needs attention. | All namespaces |
| B | Investigate the unhealthy workloads in payments. Show me their relationships, recent events, container restarts and the likely causes. | All namespaces, in the same chat as A |
| C | Compare container image versions between production and staging, and show certificates expiring in the next 30 days. | All namespaces, new chat |

Schema-aware field selection is on for the recording. C then needs one lookup for all certificate dates; without it, each certificate is a lookup of its own.

The data for B and C is in [infra/demo-cluster/video](../infra/demo-cluster/video).

## Component coverage

Every component was drawn in the app from a scripted answer. "Seen" is where the model chose it by itself in the test runs.

| Component | A question that brings it up | Data it needs | Draws and responds | Seen |
|---|---|---|---|---|
| CardHeader, InlineHeader, TextContent | Any | Any | Yes | A, B, C |
| SnippetCardBlock, SnippetCardItem, IconText, Icon, Text, BoldText | A | Any | Yes; a long right-hand text squeezes the label | A, B, C |
| PieChart | A | Workloads or pods in several states | Yes | A, B |
| BarChart, Series | A | Several namespaces with requests, metrics-server | Yes | A |
| HorizontalBarChart | A, or "which warnings come up most?" | Events, or pods per node | Yes | A |
| SingleStackedBarChart | "How are the pods split between namespaces?" | Several namespaces | Yes | A, once, with wrong labels |
| LineChart | "How did memory use in shop change over the last hour?" | Prometheus | Yes | B |
| AreaChart | "Show total memory use per namespace over the last day" | Prometheus | Yes | Not in these runs |
| Table, Col | A, C | Any | Yes, with pages of ten; **columns cannot be sorted** | A, B, C |
| EntityList | "Which settings does fraud-check use?" | Any | Yes | C |
| TagBlock | "Which image tags run in staging?" | Any | Yes | Not in these runs |
| ListBlock, ListItem | "What should I look at first?" | Unhealthy workloads | Yes | A |
| Callout | A, B | Anything unusual | Yes; **an error looks the same as a warning** | A, B, C |
| CodeBlock | B | A crashing container with logs | Yes | B |
| Tabs, TabItem | A | Several topics in one answer | Yes, tabs switch | A |
| SectionBlock, SectionItem | A | Several topics in one answer | Yes, sections fold | A |
| Accordion, AccordionItem | B | Logs or detail | Draws; folding was not tried | B |
| Separator | Any | Any | Yes | A, C |
| PodGrid | B | Failing and healthy pods | Yes | A, B |
| ResourceAllocation | "Compare CPU and memory requests, limits and usage in shop" | metrics-server | Yes | A, B |
| InfoPanel with PanelStats, PanelRelated, PanelPods, PanelFacts, PanelConditions, PanelLabels | B, or "what is wrong with ledger?" | One troubled workload behind a Service | Yes; related objects ask a follow-up when clicked, labels unfold | B |
| FollowUpBlock, FollowUpItem | Any | Any | Yes; asks the question when clicked | A, B, C |

Not in the app: a topology map, an event timeline and a log viewer. B covers them with the chain of related objects in each InfoPanel, a table of events and code blocks with the logs.

`Slice` and `Tag` were registered, but nothing could hold them, so an answer that used them lost that part. They were removed.

## Shot list

The video is on [YouTube](https://youtu.be/NVq-_pUykJY): 75 seconds, 1920 x 1080 at 60 frames a second, with music. The footage sits in a window under the caption, so a caption never covers the app.

The cut is on a grid of 128 beats of 0.585 seconds (about 102.6 beats a minute). Every scene starts on a bar.

| Time | Beat | Caption | On screen | Speed |
|---|---|---|---|---|
| 0:00 | 0 | Logo, "You know what you want to find out. You shouldn't need to know which dashboard to open." | Title card | |
| 0:05 | 8 | KubeScryer | Metric cards, donut and bar charts from A | Normal |
| 0:07 | 12 | Explore Kubernetes in natural language | New chat, cluster selector | Normal |
| 0:09 | 16 | Ask a question | A is typed | 2x |
| 0:12 | 20 | Watch the interface take shape | Lookups, then cards, donut, table and namespace charts as they stream | Normal; the wait is 12x and the long list of pods 6x |
| 0:21 | 36 | Real data. Interactive answers. | Donut and bar tooltips, next table page | Normal |
| 0:28 | 48 | Dig deeper | B in the same chat: lookups, table, pods | Typing 2x, the wait 10x, the rest normal |
| 0:35 | 60 | An interface for every investigation | Events, the panel of payments-api and its chain of related objects, likely causes | Normal |
| 0:44 | 76 | Explore beyond predefined dashboards | C in a new chat: image versions, then certificates | Typing 2x, the wait 6x, the rest normal |
| 0:51 | 88 | See what the AI sees | The cost of C in large type; then the inspector: steps, chosen fields, data sent, request content | Normal |
| 1:03 | 108 | Runs locally. Your choice of model. | Pin, project, model and privacy settings | Normal |
| 1:10 | 120 | Ask questions. See your cluster. | Logo and GitHub address | |

The music is an original dark electronic piece, made by a script on the same grid. It holds back while an answer is awaited and comes in on the beat where the answer appears. Tooltips, clicks, the cost and the data figures each get a note on their own beat.

Rules for the edit:

- Footage that runs faster than it was recorded carries a speed label the whole time.
- Scenes are cut short, still moments are shortened or held to meet the beat, and the best of several takes is used. Nothing in the app is made up: A and B are one real chat, C is another, and the numbers for C (11 seconds, 35.8K tokens, $0.0008, 62 kB read, 5.9 kB given to the model) are of the answer shown.
- The charts and panels that are explored are the same answers, opened again after they were finished.
- "Runs locally" is about KubeScryer. The model in the video is a hosted one, and the inspector says so on screen.
- A native drop-down list does not show in the recording, so the cluster selector is only pointed at.

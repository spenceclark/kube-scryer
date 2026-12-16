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
| Accordion, AccordionItem | B | Logs or detail | Yes, items fold | B |
| Separator | Any | Any | Yes | A, C |
| PodGrid | B | Failing and healthy pods | Yes | A, B |
| ResourceAllocation | "Compare CPU and memory requests, limits and usage in shop" | metrics-server | Yes | A, B |
| InfoPanel with PanelStats, PanelRelated, PanelPods, PanelFacts, PanelConditions, PanelLabels | B, or "what is wrong with ledger?" | One troubled workload behind a Service | Yes; related objects ask a follow-up when clicked, labels unfold | B |
| FollowUpBlock, FollowUpItem | Any | Any | Yes; asks the question when clicked | A, B, C |

Not in the app: a topology map, an event timeline and a log viewer. B covers them with the chain of related objects in each InfoPanel, a table of events and code blocks with the logs.

`Slice` and `Tag` were registered, but nothing could hold them, so an answer that used them lost that part. They were removed.

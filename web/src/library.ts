// The one component library: what the browser can render and what the model is told about.
// The prompt is generated from this module (`npm run prompt`), and the build fails when the
// generated file is stale, so the two cannot drift apart.
import { openuiChatLibrary } from "@openuidev/react-ui/genui-lib";
import { createLibrary, type PromptOptions } from "@openuidev/react-lang";
import {
  InfoPanel,
  PanelConditions,
  PanelFacts,
  PanelLabels,
  PanelPods,
  PanelRelated,
  PanelStats,
} from "./k8s/InfoPanel";
import { PodGrid } from "./k8s/PodGrid";
import { ResourceAllocation } from "./k8s/ResourceAllocation";

const SLOTS = ["Card.children", "SectionItem.content", "TabItem.content", "AccordionItem.content"];

// Not useful for reading a cluster. Forms and buttons suggest the app can change things, and
// images would load remote addresses. Dropping them also shortens the prompt.
const REMOVED = [
  ..."Image ImageBlock ImageGallery MarkDownRenderer TextCallout EditableTable".split(" "),
  ..."Form FormControl Label Input TextArea Select SelectItem DatePicker Slider".split(" "),
  ..."CheckBoxGroup CheckBoxItem RadioGroup RadioItem SwitchGroup SwitchItem".split(" "),
  ..."Chips ChipItem OptionCards OptionCard Button Buttons IconButton".split(" "),
  ..."RadarChart RadialChart ScatterChart ScatterSeries Point Carousel Steps StepsItem".split(" "),
  ..."ContextCardBlock ContextCardItem CompositeCardBlock CompositeCardItem".split(" "),
  ..."VisualCardBlock VisualCardItem OverviewCardBlock OverviewCardItem".split(" "),
  ..."ImageText ImageTextLarge MetricIndicatorInline MetricIndicatorWithStrikethrough".split(" "),
  ..."Slice Tag".split(" "), // PieChart and TagBlock take plain strings, so these never draw
];

const PANEL_BLOCKS = [PanelStats, PanelRelated, PanelPods, PanelFacts, PanelConditions, PanelLabels];
const PANEL_NOTES = [
  "- describe_item returns an `item` whose parts fit these blocks: copy `stats`, `related`, `pods`, `facts`, `conditions` and `labels` into them. Leave out a block whose part is absent.",
  "- Usual order for a pod or workload: stats, related, pods (when there are several), facts, conditions, labels. For a node: stats, pods, facts, conditions, labels.",
  "- Adapt it to the question: put what it asks about first, choose the stats and facts that bear on it, add one from another tool, and drop blocks that do not help. A general question gets all of them.",
  "- For a kind that describe_item does not know, such as a Service or a PersistentVolumeClaim, fill the same blocks from get_resource. Pass a condition only when you are sure whether it is ok.",
];

const extended = openuiChatLibrary.extend!({
  components: {
    add: [
      { component: PodGrid, slots: SLOTS },
      { component: ResourceAllocation, slots: SLOTS },
      { component: InfoPanel, slots: ["Card.children"] },
      ...PANEL_BLOCKS, // only an InfoPanel holds these; its schema says so
    ],
    remove: REMOVED,
  },
});

// `remove` leaves the stock usage notes in place, so drop the ones about components that are gone.
const STALE = new RegExp(`\\b(${REMOVED.join("|")}|carousels?|OverviewCard|MetricIndicator|sources|rows where)\\b`, "i");

export const library = createLibrary({
  root: extended.root,
  components: Object.values(extended.components),
  componentGroups: [
    ...(extended.componentGroups ?? []).map((group) => ({
      ...group,
      notes: group.notes?.filter((note) => !STALE.test(note)),
    })),
    {
      name: "Info panel",
      components: ["InfoPanel", ...PANEL_BLOCKS.map((block) => block.name)],
      notes: PANEL_NOTES,
    },
  ],
});

// The stock options are not used: their first rule tells the model to "generate
// realistic/plausible data", which is the last thing a cluster explorer may do.
export const promptOptions: PromptOptions = {
  additionalRules: [
    "Show only values from tool results. When a value is missing, say so; never estimate it.",
    "Every program is a single Card. It is the only layout container.",
    "A question about one pod, workload, node or other object: InfoPanel, first in the Card. Its summary states the finding, so it replaces the CardHeader. Below it goes only what it cannot hold, such as logs, a chart, a Callout or a short explanation. Never repeat what the panel shows.",
    "Any other answer starts with a CardHeader that states the finding, not the topic.",
    "Pod or replica health: PodGrid, with status strings verbatim from the tool result. Pass namespace when the scope is every namespace. For more than 40 pods show the problem pods and state the counts.",
    "Requests, limits or usage of workloads or pods: ResourceAllocation, one per resource, each with rows of its own (never the CPU rows again for memory), with the tool's quantities verbatim. Never convert units or add quantities up yourself. Before you write that everything has headroom, check every usage_percent_of_limit.",
    "Parts of one whole, such as workloads or pods by status: PieChart with the donut variant, at most six slices. Pods per node: a stacked bar of ready and not ready. Resources across namespaces: BarChart from `by_namespace` with a series for requested and one for used, one chart for CPU and one for memory.",
    "Other comparisons: Table. Charts only for plain numbers that a tool returned; use HorizontalBarChart for long names. Never chart a value the tool did not measure.",
    "Never pass `visible` to a Callout: it would make a warning disappear.",
    "Use Callout for missing access, missing metrics, truncated results and failed lookups: warning when data is incomplete, error when a lookup failed. Use success only when the data covers everything asked about.",
    "Each column of a Table is a Col(...) and each line or bar group of a chart is a Series(...). A bare array in their place draws nothing.",
    "Table is column-oriented: each Col holds plain strings or numbers, and all columns have the same length.",
    "SnippetCardBlock is for two to four headline numbers. The first argument of IconText is always an Icon(...), never a string.",
    "Accordion is for supplementary detail only, and comes last.",
    "Never write links, URLs to open, or text that claims you can change the cluster.",
    "End the last Card, and only that one, with a FollowUpBlock of two or three questions you can answer with your tools.",
  ],
  examples: [
    `One object and why it fails, so what explains that comes first:

root = Card([panel, logs, followUps])
panel = InfoPanel("Pod", "cart-7d9-x1", "CrashLoopBackOff", "It runs out of memory within a minute of starting.", [stats, facts, related, conditions, labels], "shop", "bad")
stats = PanelStats([{title: "Restarts", value: "12", notes: ["last exit 137 (OOMKilled)", "2026-01-05 09:14 UTC"]}, {title: "Memory", resource: "memory", usage: null, request: "128Mi", limit: "256Mi"}])
facts = PanelFacts([{name: "Image", value: "cart:2.1"}, {name: "Started", value: "2026-01-05 08:02 UTC"}])
related = PanelRelated([{kind: "Service", name: "cart"}, {kind: "Deployment", name: "cart"}, {kind: "Pod", name: "cart-7d9-x1", health: "bad", current: true}, {kind: "Node", name: "pool-a1"}])
conditions = PanelConditions([{name: "Ready", ok: false, reason: "ContainersNotReady: containers with unready status: [main]"}, {name: "Scheduled", ok: true}])
labels = PanelLabels(["app=cart", "pod-template-hash=7d9"])
logs = CodeBlock("text", "loading the catalogue")
followUps = FollowUpBlock([f1])
f1 = FollowUpItem("How did the memory of cart change in the last hour?")`,
    `Workload health with partial access:

root = Card([head, gap, pods, followUps])
head = CardHeader("One of two workloads is failing", "Namespaces shop and web")
gap = Callout("warning", "Not every namespace was read", "No access to: vault. Its workloads are not included.")
pods = PodGrid([{name: "cart-7d9-x1", status: "CrashLoopBackOff", ready: false, restarts: 12, reason: "main: last exit 137 (OOMKilled)", owner: "cart", namespace: "shop"}, {name: "site-5f6-k2", status: "Running", ready: true, restarts: 0, owner: "site", namespace: "web"}], "Pods")
followUps = FollowUpBlock([f1, f2])
f1 = FollowUpItem("How close is cart to its memory limit?")
f2 = FollowUpItem("Show the last log lines of cart before it crashed")`,
    `Requests against usage, with one workload that was not measured:

root = Card([head, facts, cpu, memory])
facts = SnippetCardBlock([a, b])
a = SnippetCardItem("workloads", IconText(Icon("boxes", "infrastructure"), "neutral", "m", "Workloads"), BoldText("number", "2"))
b = SnippetCardItem("unmeasured", IconText(Icon("gauge", "status"), "warning", "m", "Without usage data"), BoldText("number", "1"))
head = CardHeader("cart has no memory headroom", "Requests, usage and limits per pod in shop")
cpu = ResourceAllocation("cpu", [{name: "cart", request: "100m", limit: "500m", usage: "45m", replicas: 2}, {name: "batch", request: "50m", usage: null, replicas: 1}])
memory = ResourceAllocation("memory", [{name: "cart", request: "128Mi", limit: "256Mi", usage: "241.5Mi", replicas: 2}, {name: "batch", request: "64Mi", usage: null, replicas: 1}])`,
    `A table:

root = Card([head, services])
head = CardHeader("Two services route to nothing", "Services without a ready endpoint")
services = Table([Col("Service", names), Col("Ready", ready, "number"), Col("Not ready", notReady, "number"), Col("Why", why)])
names = ["search", "legacy"]
ready = [0, 0]
notReady = [2, 0]
why = ["Both pods fail their readiness probe", "No pod matches the selector app=legacy"]`,
  ],
};

// The one component library: what the browser can render and what the model is told about.
// The prompt is generated from this module (`npm run prompt`), and the build fails when the
// generated file is stale, so the two cannot drift apart.
import { openuiChatLibrary } from "@openuidev/react-ui/genui-lib";
import { createLibrary, type PromptOptions } from "@openuidev/react-lang";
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
];

const extended = openuiChatLibrary.extend!({
  components: {
    add: [
      { component: PodGrid, slots: SLOTS },
      { component: ResourceAllocation, slots: SLOTS },
    ],
    remove: REMOVED,
  },
});

// `remove` leaves the stock usage notes in place, so drop the ones about components that are gone.
const STALE = new RegExp(`\\b(${REMOVED.join("|")}|carousels?|OverviewCard|MetricIndicator|sources|rows where)\\b`, "i");

export const library = createLibrary({
  root: extended.root,
  components: Object.values(extended.components),
  componentGroups: extended.componentGroups?.map((group) => ({
    ...group,
    notes: group.notes?.filter((note) => !STALE.test(note)),
  })),
});

// The stock options are not used: their first rule tells the model to "generate
// realistic/plausible data", which is the last thing a cluster explorer may do.
export const promptOptions: PromptOptions = {
  additionalRules: [
    "Show only values from tool results. When a value is missing, say so; never estimate it.",
    "Every program is a single Card. It is the only layout container.",
    "Start the first Card with a CardHeader that states the finding, not the topic.",
    "Pod or replica health: PodGrid, with status strings verbatim from the tool result. Pass namespace when the scope is every namespace. For more than 40 pods show the problem pods and state the counts.",
    "Requests, limits or usage of workloads or pods: ResourceAllocation, one per resource, with the tool's quantities verbatim. Never convert units or add quantities up yourself. Before you write that everything has headroom, check every usage_percent_of_limit.",
    "Other comparisons: Table. Charts only for plain numbers that a tool returned; use HorizontalBarChart for long names. Never chart a value the tool did not measure.",
    "Never pass `visible` to a Callout: it would make a warning disappear.",
    "Use Callout for missing access, missing metrics, truncated results and failed lookups: warning when data is incomplete, error when a lookup failed. Use success only when the data covers everything asked about.",
    "Table is column-oriented: each Col holds plain strings or numbers, and all columns have the same length.",
    "SnippetCardBlock is for two to four headline numbers. The first argument of IconText is always an Icon(...), never a string.",
    "Accordion is for supplementary detail only, and comes last.",
    "Never write links, URLs to open, or text that claims you can change the cluster.",
    "End the last Card, and only that one, with a FollowUpBlock of two or three questions you can answer with your tools.",
  ],
  examples: [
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

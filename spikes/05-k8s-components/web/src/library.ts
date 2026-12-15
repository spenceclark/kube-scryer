// The one registered library: stock OpenUI chat components plus the Kubernetes ones.
// The model prompt is generated from this same module (see README: `npm run prompt`).
import { openuiChatLibrary, openuiChatPromptOptions } from "@openuidev/react-ui/genui-lib";
import { PodGrid } from "./k8s/PodGrid";
import { ResourceAllocation } from "./k8s/ResourceAllocation";

// Slots put the new components into the parents' child unions, so the model may place them
// in a Card, a SectionItem or a TabItem like any stock component.
const SLOTS = ["Card.children", "SectionItem.content", "TabItem.content"];

export const library = openuiChatLibrary.extend!({
  components: {
    add: [
      { component: PodGrid, slots: SLOTS },
      { component: ResourceAllocation, slots: SLOTS },
    ],
  },
});

export const stockLibrary = openuiChatLibrary;

const K8S_RULES = [
  "For pod or replica health, use PodGrid with every pod from the tool result (status strings verbatim).",
  "For requests, limits or usage, use ResourceAllocation (one per resource) with raw Kubernetes quantities; do not convert units yourself.",
  "Use stock Table or charts for other comparisons (e.g. counts per namespace, lists of services).",
];

export const promptOptions = {
  ...openuiChatPromptOptions,
  additionalRules: [...(openuiChatPromptOptions.additionalRules ?? []), ...K8S_RULES],
  examples: [
    ...(openuiChatPromptOptions.examples ?? []),
    [
      'root = Card([head, grid, cpu])',
      'head = CardHeader("shop workloads", "3 deployments, 7 pods")',
      'grid = PodGrid([{name: "web-1", status: "Running", ready: true, restarts: 0, owner: "web"}, {name: "checkout-1", status: "Running", ready: false, reason: "Readiness probe failed", owner: "checkout"}], "Pods in shop")',
      'cpu = ResourceAllocation("cpu", [{name: "web", request: "50m", limit: "100m", usage: null, replicas: 3}])',
    ].join("\n"),
  ],
};

export const stockPromptOptions = openuiChatPromptOptions;

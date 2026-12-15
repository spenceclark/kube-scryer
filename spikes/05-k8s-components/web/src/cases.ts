// Hand-authored OpenUI Lang programs for the component harness. Facts come from the spike 4
// fixtures: shop has web 3/3 (50m/32Mi), api 2/2 (0.25 CPU/256Mi, limits 500m/0.5Gi),
// checkout 0/2 (100m/64Mi, readiness probe fails). Totals: 850m CPU, 736Mi memory.

export interface Case {
  id: string;
  title: string;
  program: string;
  /** Text that must appear in the rendered output. */
  expectText?: string[];
  /** Text that must NOT appear (e.g. invented values). */
  rejectText?: string[];
  /** Components (data-testid) that must render. */
  expectComponents?: string[];
  /** Whether onError should report something. */
  expectErrors?: boolean;
}

const SHOP_PODS = `[{name: "web-6bd9c-47nhg", status: "Running", ready: true, restarts: 0, owner: "web"}, {name: "web-6bd9c-9shlf", status: "Running", ready: true, restarts: 0, owner: "web"}, {name: "web-6bd9c-xgp68", status: "Running", ready: true, restarts: 0, owner: "web"}, {name: "api-bf587-842kn", status: "Running", ready: true, restarts: 0, owner: "api"}, {name: "api-bf587-b79td", status: "Running", ready: true, restarts: 0, owner: "api"}, {name: "checkout-65cfc-8742r", status: "Running", ready: false, restarts: 0, reason: "Readiness probe failed", owner: "checkout"}, {name: "checkout-65cfc-b5z2r", status: "Running", ready: false, restarts: 0, reason: "Readiness probe failed", owner: "checkout"}]`;

const SHOP_CPU = `[{name: "web", request: "50m", limit: "100m", usage: null, replicas: 3}, {name: "api", request: "0.25", limit: "500m", usage: null, replicas: 2}, {name: "checkout", request: "100m", usage: null, replicas: 2}]`;
const SHOP_MEM = `[{name: "web", request: "32Mi", limit: "64Mi", usage: null, replicas: 3}, {name: "api", request: "256Mi", limit: "0.5Gi", usage: null, replicas: 2}, {name: "checkout", request: "64Mi", usage: null, replicas: 2}]`;

export const CASES: Case[] = [
  {
    id: "full",
    title: "Stock and Kubernetes components together",
    program: [
      "root = Card([head, grid, cpu, mem, table, chart])",
      'head = CardHeader("shop namespace", "3 deployments, 7 pods")',
      `grid = PodGrid(${SHOP_PODS}, "Pods in shop")`,
      `cpu = ResourceAllocation("cpu", ${SHOP_CPU})`,
      `mem = ResourceAllocation("memory", ${SHOP_MEM})`,
      'table = Table([Col("Deployment", ["web", "api", "checkout"]), Col("Ready", ["3/3", "2/2", "0/2"])])',
      'chart = BarChart(["web", "api", "checkout"], [Series("Ready replicas", [3, 2, 0])])',
    ].join("\n"),
    expectText: ["5/7 ready", "850m", "736 MiB", "Readiness probe failed", "usage not available"],
    expectComponents: ["PodGrid", "ResourceAllocation"],
    expectErrors: false,
  },
  {
    id: "empty",
    title: "Empty data",
    program: ["root = Card([g, r])", "g = PodGrid([])", 'r = ResourceAllocation("cpu", [])'].join("\n"),
    expectText: ["No pods.", "No workloads.", "0/0 ready"],
    expectComponents: ["PodGrid", "ResourceAllocation"],
    expectErrors: false,
  },
  {
    id: "partial",
    title: "Missing optional fields, unknown status, bad quantity, metric unavailable",
    program: [
      "root = Card([g, r])",
      'g = PodGrid([{name: "a-1", status: "CrashLoopBackOff", restarts: 14}, {name: "b-1", status: "Pending"}, {name: "c-1", status: "Weird"}, {name: "d-1", status: "Succeeded"}])',
      'r = ResourceAllocation("memory", [{name: "a", request: "128Mi", usage: "200Mi"}, {name: "b", request: "12 gigs", usage: null}, {name: "c"}])',
    ].join("\n"),
    expectText: ["14 restarts", "Pending", "12 gigs?", "n/a", "200 MiB"],
    expectComponents: ["PodGrid", "ResourceAllocation"],
  },
  {
    id: "wrong-types",
    title: "Wrong prop types",
    program: [
      "root = Card([g, r, g2])",
      'g = PodGrid("not-an-array", 42)',
      'r = ResourceAllocation("gpu", [{name: "x", request: "1"}])',
      'g2 = PodGrid([{name: 7, status: "Running"}, {status: "Running"}, {name: "ok-1", status: "Running", ready: true}])',
    ].join("\n"),
    expectErrors: true,
  },
  {
    id: "unknown-component",
    title: "Unknown component name",
    program: [
      "root = Card([t, gauge, g])",
      'gauge = ClusterGauge(42, "cpu")',
      't = TextContent("Before the unknown component")',
      'g = PodGrid([{name: "web-1", status: "Running", ready: true}])',
    ].join("\n"),
    expectText: ["Before the unknown component", "1/1 ready"],
    expectErrors: true,
  },
  {
    id: "malformed",
    title: "Malformed syntax",
    program: [
      "root = Card([g, t",
      'g = PodGrid([{name: "web-1", status: "Running", ready: true}',
      "this is not openui lang at all ((",
      't = TextContent("still here")',
    ].join("\n"),
  },
  {
    id: "injection",
    title: "HTML, script and javascript: URLs in data",
    program: [
      "root = Card([h, g, r, t])",
      'h = CardHeader("<script>window.__xss=1</script>", "<b>bold?</b>")',
      'g = PodGrid([{name: "<img src=x onerror=\\"window.__xss=2\\">", status: "<script>window.__xss=3</script>", owner: "<a href=javascript:window.__xss=4>x</a>"}])',
      'r = ResourceAllocation("cpu", [{name: "<iframe src=javascript:window.__xss=5>", request: "javascript:alert(1)"}])',
      't = TextContent("[click me](javascript:window.__xss=6) and <img src=x onerror=\\"window.__xss=7\\">")',
    ].join("\n"),
    expectText: ["<img src=x onerror=", "<iframe src=javascript:"],
    expectComponents: ["PodGrid", "ResourceAllocation"],
  },
];

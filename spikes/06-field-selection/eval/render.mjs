// Reads runs from stdin and parses each answer with the app's own component library, so checks
// look at what would be drawn, not at program text.
//   in:  [{segments: [[[seconds, text], ...], ...]}]
//   out: [{records: [[string, ...]], components: [...], invalid: n, firstVisual: seconds|null}]
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const web = fileURLToPath(new URL("../../../web/", import.meta.url));
const require = createRequire(web + "package.json");
const load = (name) => import(pathToFileURL(require.resolve(name)).href);
const { createServer } = await load("vite");
const vite = await createServer({ root: web, logLevel: "error", server: { middlewareMode: true }, ssr: { noExternal: [/@openuidev/] } });
const { library } = await vite.ssrLoadModule("/src/library.ts");
const { programs } = await vite.ssrLoadModule("/src/programs.ts");
const { createParser } = await vite.ssrLoadModule("@openuidev/react-lang");
const parser = createParser(library.toJSONSchema());

const isNode = (v) => v && typeof v === "object" && v.type === "element";
const str = (v) => (v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v));
const DATA = new Set(["Table", "PodGrid", "ResourceAllocation", "BarChart", "HorizontalBarChart", "PieChart", "EntityList", "ListBlock", "SingleStackedBarChart", "SnippetCardBlock", "TagBlock"]);

function walk(node, trail, out) {
  if (Array.isArray(node)) {
    let heading = [];
    for (const child of node) {
      if (isNode(child) && child.typeName === "InlineHeader") heading = [str(child.props.heading)];
      walk(child, [...trail, ...heading], out);
    }
    return;
  }
  if (!isNode(node)) return;
  const p = node.props ?? {};
  out.components.push(node.typeName);
  const add = (cells) => out.records.push([...trail, ...cells.map(str)]);
  switch (node.typeName) {
    case "Table": {
      const cols = (p.columns ?? []).map((c) => (Array.isArray(c?.props?.data) ? c.props.data : []));
      const height = Math.max(0, ...cols.map((c) => c.length));
      for (let i = 0; i < height; i++) add(cols.map((c) => c[i]));
      return;
    }
    case "PodGrid":
      for (const pod of p.pods ?? []) add([p.title, ...Object.entries(pod ?? {}).map(([k, v]) => (k === "restarts" ? v : v))]);
      return;
    case "BarChart": case "HorizontalBarChart":
      (p.labels ?? []).forEach((label, i) => add([label, ...(p.series ?? []).map((s) => s?.props?.values?.[i])]));
      return;
    case "PieChart": case "SingleStackedBarChart":
      (p.labels ?? []).forEach((label, i) => add([label, p.values?.[i]]));
      return;
    case "EntityList":
      for (const row of p.rows ?? []) add([row?.left, row?.right]);
      return;
    case "ResourceAllocation": {
      const list = Object.values(p).find(Array.isArray) ?? [];
      for (const item of list) add([p.resource, p.title, ...Object.values(item ?? {})]);
      return;
    }
    case "TagBlock":
      add(p.tags ?? []);
      return;
    case "ListItem":
      add([p.title, p.subtitle]);
      return;
    case "TextContent": out.text.push(str(p.text)); return;
    case "Callout": out.text.push(`${str(p.title)} ${str(p.description)}`); return;
    case "CardHeader": out.text.push(`${str(p.title)} ${str(p.subtitle)}`); return;
  }
  const label = ["TabItem", "SectionItem", "AccordionItem"].includes(node.typeName) ? [str(p.trigger)] : [];
  if (node.typeName === "SnippetCardItem") add([p.lhs?.props && Object.values(p.lhs.props).filter((v) => typeof v === "string").join(" "), p.rhs?.props?.text]);
  for (const value of Object.values(p)) walk(value, [...trail, ...label], out);
}

function look(text) {
  const out = { records: [], components: [], text: [], invalid: 0 };
  for (const program of programs(text)) {
    const result = parser.parse(program);
    if (result.root) walk(result.root, [], out);
    out.invalid += (result.meta?.errors ?? []).length;
  }
  return out;
}

const runs = JSON.parse(readFileSync(0, "utf8"));
const answers = runs.map(({ segments }) => {
  const total = { records: [], components: [], text: [], invalid: 0, firstVisual: null };
  for (const segment of segments) {
    let text = "";
    for (const [at, delta] of segment) {
      text += delta;
      if (total.firstVisual === null && delta.includes("\n")) {
        const now = look(text.slice(0, text.lastIndexOf("\n")));
        if (now.records.length && now.components.some((c) => DATA.has(c))) total.firstVisual = at;
      }
    }
    const done = look(text);
    if (total.firstVisual === null && done.records.length) total.firstVisual = segment.at(-1)?.[0] ?? null;
    for (const key of ["records", "components", "text"]) total[key].push(...done[key]);
    total.invalid += done.invalid;
  }
  return total;
});
await vite.close();
process.stdout.write(JSON.stringify(answers));

import { defineComponent, useIsStreaming, useTriggerAction } from "@openuidev/react-lang";
import { createContext, useContext, useState, type ReactNode } from "react";
import { z } from "zod/v4";
import { itemHealth, podHealth, statHealth } from "./health";
import { gauge, question, shortName, splitLabel } from "./panel";

// A frame and its blocks. The model chooses which blocks an answer needs and in what order; colours
// and limits are decided here. Anything may be missing or partial while an answer streams in.

const HealthSchema = z.enum(["ok", "warn", "bad", "done", "unknown"]);
const Namespace = createContext<string | undefined>(undefined);

/** Items may be partial while streaming: drop anything without its name. */
function rows<T>(raw: unknown, key: keyof T): T[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((r): r is T => typeof r === "object" && r !== null && typeof (r as T)[key] === "string");
}

const words = (raw: unknown) =>
  Array.isArray(raw) ? raw.filter((r): r is string => typeof r === "string") : [];

function Block({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="ks-ip-block-head">
        <span>{title}</span>
        {aside}
      </div>
      {children}
    </section>
  );
}

// Icons ------------------------------------------------------------------------------------------

const BOX = "a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2Z";
const GRID =
  "M4 3h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm11 0h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM4 14h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1Zm11 0h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1Z";
const ICONS: [RegExp, string][] = [
  [/^pod$/i, "M12 2.8 20 7.4v9.2l-8 4.6-8-4.6V7.4ZM4.3 7.6l7.7 4.4 7.7-4.4M12 12v9"],
  [/^node$/i, `M5 4h14${BOX}M5 13h14${BOX}M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6`],
  [/ingress|gateway|route/i, "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"],
  [/^service$/i, "M7 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM21 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM21 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM7 11l10-4M7 13l10 4"],
  [/job/i, "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2"],
  [/volume|storage/i, "M20 6c0 1.7-3.6 3-8 3S4 7.7 4 6s3.6-3 8-3 8 1.3 8 3ZM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"],
];

function Icon({ kind, size }: { kind: string; size: number }) {
  return (
    <svg className="ks-ip-icon" width={size} height={size} viewBox="0 0 24 24" aria-hidden>
      <path d={ICONS.find(([match]) => match.test(kind))?.[1] ?? GRID} />
    </svg>
  );
}

// Blocks -----------------------------------------------------------------------------------------

const StatSchema = z.object({
  title: z.string(),
  value: z.string().optional(),
  notes: z.array(z.string()).optional(),
  resource: z.enum(["cpu", "memory"]).optional(),
  usage: z.string().nullable().optional(),
  request: z.string().optional(),
  limit: z.string().optional(),
  total: z.string().optional(),
});
type Stat = z.infer<typeof StatSchema>;

function Arc(props: { radius: number; width: number; percent: number; className: string }) {
  const around = 2 * Math.PI * props.radius;
  return (
    <circle
      className={props.className}
      cx="38"
      cy="38"
      r={props.radius}
      strokeWidth={props.width}
      strokeDasharray={`${(around * props.percent) / 100} ${around}`}
      transform="rotate(-90 38 38)"
    />
  );
}

function Ring({ stat }: { stat: Stat }) {
  const g = gauge(stat, stat.resource === "memory" ? "memory" : "cpu");
  return (
    <div className="ks-ip-stat">
      <div className={`ks-ip-ring${g.hot ? " ks-ip-hot" : ""}${g.used === null ? " ks-ip-unmeasured" : ""}`}>
        <svg width="76" height="76" aria-hidden>
          <circle className="ks-ip-track" cx="38" cy="38" r="32" strokeWidth="6" />
          <circle className="ks-ip-track ks-ip-inner" cx="38" cy="38" r="24.5" strokeWidth="3" />
          {g.used ? <Arc className="ks-ip-used" radius={32} width={6} percent={g.used} /> : null}
          {g.requested ? <Arc className="ks-ip-asked" radius={24.5} width={3} percent={g.requested} /> : null}
        </svg>
        <b>{g.label}</b>
      </div>
      <Notes title={stat.title} lines={g.hot ? [...g.lines, "near its limit"] : g.lines} />
    </div>
  );
}

function Notes({ title, lines }: { title: string; lines: string[] }) {
  return (
    <div className="ks-ip-notes">
      <strong>{title}</strong>
      {lines.map((line, i) => (
        <span key={i}>{line}</span>
      ))}
    </div>
  );
}

export const PanelStats = defineComponent({
  name: "PanelStats",
  props: z.object({ stats: z.array(StatSchema).default([]) }),
  description:
    "Two to four big numbers. With `resource` it is a ring of usage and request against the limit " +
    "(or a node's total): pass the quantities verbatim, and usage null when not measured. Otherwise " +
    '`value` is the number, such as "54" or "1/3", with short notes. Colours are automatic.',
  component: ({ props }) => {
    const stats = rows<Stat>(props.stats, "title");
    if (stats.length === 0) return null;
    return (
      <div>
        <div className="ks-ip-stats">
          {stats.map((stat, i) =>
            stat.resource ? (
              <Ring key={i} stat={stat} />
            ) : (
              <div key={i} className="ks-ip-stat">
                <div className={`ks-ip-value ks-ip-${statHealth(stat.title, stat.value)}`}>{stat.value ?? "n/a"}</div>
                <Notes title={stat.title} lines={words(stat.notes)} />
              </div>
            ),
          )}
        </div>
        {stats.some((s) => s.resource) && (
          <div className="ks-ip-legend">
            <span>
              <i className="ks-ip-used" /> in use
            </span>
            {stats.some((s) => s.resource && s.request) && (
              <span>
                <i className="ks-ip-asked" /> requested
              </span>
            )}
          </div>
        )}
      </div>
    );
  },
});

const RelatedSchema = z.object({
  kind: z.string(),
  name: z.string(),
  health: HealthSchema.optional(),
  current: z.boolean().optional(),
});

export const PanelRelated = defineComponent({
  name: "PanelRelated",
  props: z.object({ items: z.array(RelatedSchema).default([]), title: z.string().optional() }),
  description:
    "The chain of objects around the item, in the order of the tool result, such as Ingress, " +
    "Service, Deployment, Pod, Node. `current` marks the item itself. The user can click the others.",
  component: ({ props }) => {
    const ask = useTriggerAction();
    const streaming = useIsStreaming();
    const namespace = useContext(Namespace);
    const items = rows<z.infer<typeof RelatedSchema>>(props.items, "name");
    if (items.length === 0) return null;
    return (
      <Block title={props.title || "Where it fits"}>
        <div className="ks-ip-chain">
          {items.map((item, i) => {
            const kind = String(item.kind ?? "");
            return (
              <div key={i} className="ks-ip-link">
                <button
                  type="button"
                  className={`ks-ip-node ks-ip-${item.health ?? "unknown"}${item.current ? " ks-ip-current" : ""}`}
                  title={item.current ? item.name : `${item.name}\nAsk about this ${kind}`}
                  disabled={streaming || item.current === true}
                  onClick={() => ask(question(kind, item.name, namespace))}
                >
                  <Icon kind={kind} size={16} />
                  <span>
                    <small>{kind}</small>
                    {shortName(kind, item.name)}
                  </span>
                </button>
              </div>
            );
          })}
        </div>
      </Block>
    );
  },
});

const ProblemSchema = z.object({
  name: z.string(),
  namespace: z.string().optional(),
  status: z.string().optional(),
  ready: z.boolean().optional(),
  reason: z.string().optional(),
});
const PodsSchema = z.object({
  failing: z.number().default(0),
  not_ready: z.number().default(0),
  ready: z.number().default(0),
  completed: z.number().default(0),
  problems: z.array(ProblemSchema).optional(),
});

const STATES = [
  ["failing", "bad", "failing"],
  ["not_ready", "warn", "not ready"],
  ["ready", "ok", "ready"],
  ["completed", "done", "completed"],
] as const;
const MAX_CELLS = 150;
const MAX_PROBLEMS = 6;

export const PanelPods = defineComponent({
  name: "PanelPods",
  props: z.object({ pods: PodsSchema, title: z.string().optional() }),
  description:
    "Every pod of a node or workload as one coloured cell, from the counts in `pods` of the tool " +
    "result, with the pods in trouble named below. Never count or list healthy pods yourself.",
  component: ({ props }) => {
    const ask = useTriggerAction();
    const streaming = useIsStreaming();
    const namespace = useContext(Namespace);
    const pods: Partial<z.infer<typeof PodsSchema>> = props.pods ?? {};
    const counts = STATES.map(([key, health, label]) => {
      const n = pods[key];
      return { health, label, n: typeof n === "number" && n > 0 ? Math.floor(n) : 0 };
    }).filter((c) => c.n > 0);
    const cells = counts.flatMap(({ health, n }) =>
      Array.from({ length: Math.min(n, MAX_CELLS) }, () => health),
    );
    const problems = rows<z.infer<typeof ProblemSchema>>(pods.problems, "name");
    const hidden = problems.length - MAX_PROBLEMS;
    const legend = (
      <div className="ks-ip-legend">
        {counts.map((c) => (
          <span key={c.label}>
            <i className={`ks-ip-fill-${c.health}`} /> {c.n} {c.label}
          </span>
        ))}
      </div>
    );
    return (
      <Block title={props.title || "Pods"} aside={legend}>
        {cells.length === 0 ? (
          <div className="ks-empty">No pods.</div>
        ) : (
          <div className="ks-ip-cells" aria-hidden>
            {cells.slice(0, MAX_CELLS).map((health, i) => (
              <i key={i} className={`ks-ip-fill-${health}`} />
            ))}
          </div>
        )}
        {problems.length > 0 && (
          <div className="ks-ip-pills ks-ip-problems">
            {problems.slice(0, MAX_PROBLEMS).map((pod, i) => (
              <button
                key={i}
                type="button"
                className={`ks-ip-problem ks-ip-${podHealth(pod) === "bad" ? "bad" : "warn"}`}
                title={[pod.name, pod.reason].filter(Boolean).join("\n")}
                disabled={streaming}
                onClick={() => ask(question("Pod", pod.name, pod.namespace ?? namespace))}
              >
                <span>{pod.name}</span>
                <em>{pod.ready === false && pod.status === "Running" ? "Not ready" : pod.status}</em>
              </button>
            ))}
            {hidden > 0 && <span className="ks-muted">and {hidden} more</span>}
          </div>
        )}
      </Block>
    );
  },
});

const FactSchema = z.object({ name: z.string(), value: z.string() });

export const PanelFacts = defineComponent({
  name: "PanelFacts",
  props: z.object({ facts: z.array(FactSchema).default([]) }),
  description: "Short facts side by side, such as image, node, IP or schedule. Values verbatim.",
  component: ({ props }) => {
    const facts = rows<z.infer<typeof FactSchema>>(props.facts, "name");
    if (facts.length === 0) return null;
    return (
      <dl className="ks-ip-facts">
        {facts.map((fact, i) => (
          <div key={i}>
            <dt>{fact.name}</dt>
            <dd>{fact.value ?? ""}</dd>
          </div>
        ))}
      </dl>
    );
  },
});

const ConditionSchema = z.object({
  name: z.string(),
  ok: z.boolean().nullable(),
  reason: z.string().optional(),
});
type Condition = z.infer<typeof ConditionSchema>;

const MARKS = {
  ok: { path: "m5 12.5 4.5 4.5L19 7.5", label: "as it should be" },
  bad: { path: "M6 6l12 12M18 6 6 18", label: "not as it should be" },
  unknown: { path: "M6 12h12", label: "not known" },
};

export const PanelConditions = defineComponent({
  name: "PanelConditions",
  props: z.object({ conditions: z.array(ConditionSchema).default([]) }),
  description:
    "The item's conditions as ticks and crosses, with the reason of those that are not ok. Pass " +
    "`ok` exactly as the tool gives it: it already knows which conditions are good when true.",
  component: ({ props }) => {
    const conditions = rows<Condition>(props.conditions, "name");
    if (conditions.length === 0) return null;
    const reasons = new Set(conditions.flatMap((c) => (c.ok !== true && c.reason ? [c.reason] : [])));
    return (
      <Block title="Conditions">
        <div className="ks-ip-pills">
          {conditions.map((c, i) => {
            const state = c.ok === true ? "ok" : c.ok === false ? "bad" : "unknown";
            const { path, label } = MARKS[state];
            return (
              <span key={i} className={`ks-ip-condition ks-ip-${state}`} title={label}>
                <svg className="ks-ip-icon" width="13" height="13" viewBox="0 0 24 24" role="img" aria-label={label}>
                  <path d={path} />
                </svg>
                {c.name}
              </span>
            );
          })}
        </div>
        {[...reasons].map((reason) => (
          <div key={reason} className="ks-ip-reason">
            {reason}
          </div>
        ))}
      </Block>
    );
  },
});

const SHOWN_LABELS = 6;

export const PanelLabels = defineComponent({
  name: "PanelLabels",
  props: z.object({ labels: z.array(z.string()).default([]) }),
  description:
    'The item\'s labels as pills, each "key=value" as the tool gives it. Pass all of them: long lists fold.',
  component: ({ props }) => {
    const [open, setOpen] = useState(false);
    const labels = words(props.labels);
    if (labels.length === 0) return null;
    const hidden = labels.length - SHOWN_LABELS;
    return (
      <Block title="Labels">
        <div className="ks-ip-pills">
          {(open ? labels : labels.slice(0, SHOWN_LABELS)).map((label, i) => {
            const { key, value } = splitLabel(label);
            return (
              <span key={i} className="ks-ip-label" title={label}>
                <em>{key}</em>
                {value && <b>{value}</b>}
              </span>
            );
          })}
          {hidden > 0 && (
            <button type="button" className="ks-ip-more" aria-expanded={open} onClick={() => setOpen(!open)}>
              {open ? "Show fewer" : `+${hidden} more`}
            </button>
          )}
        </div>
      </Block>
    );
  },
});

// The frame --------------------------------------------------------------------------------------

const BlockRef = z.union([
  PanelStats.ref,
  PanelRelated.ref,
  PanelPods.ref,
  PanelFacts.ref,
  PanelConditions.ref,
  PanelLabels.ref,
]);

/** Whether a condition shown in one of the blocks failed. */
function hasFailed(blocks: unknown): boolean {
  if (!Array.isArray(blocks)) return false;
  const shown = blocks as ({ props?: { conditions?: unknown } } | null)[];
  return shown.some((b) => rows<Condition>(b?.props?.conditions, "name").some((c) => c.ok === false));
}

export const InfoPanel = defineComponent({
  name: "InfoPanel",
  props: z.object({
    kind: z.string(),
    name: z.string(),
    status: z.string(),
    summary: z.string(),
    blocks: z.array(BlockRef).default([]),
    namespace: z.string().optional(),
    health: HealthSchema.optional(),
  }),
  description:
    "A panel about ONE object of any kind: its name, status and a one-line finding, above the " +
    "blocks that matter for the question. Status and health verbatim from the tool result.",
  component: ({ props, renderNode }) => {
    const kind = props.kind ?? "";
    return (
      <Namespace value={props.namespace || undefined}>
        <article
          className={`ks-ip ks-ip-${itemHealth(props.status, props.health, hasFailed(props.blocks))}`}
          data-testid="InfoPanel"
        >
          <header className="ks-ip-head">
            <div className="ks-ip-badge">
              <Icon kind={kind} size={26} />
            </div>
            <div className="ks-ip-title">
              <span>
                {kind}
                {props.namespace && (
                  <>
                    {" in "}
                    <b>{props.namespace}</b>
                  </>
                )}
              </span>
              <h3>{props.name}</h3>
            </div>
            {props.status && <div className="ks-ip-status">{props.status}</div>}
          </header>
          {props.summary && <p className="ks-ip-summary">{props.summary}</p>}
          <div className="ks-ip-blocks">{renderNode(props.blocks)}</div>
        </article>
      </Namespace>
    );
  },
});

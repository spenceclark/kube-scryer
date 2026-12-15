import { defineComponent } from "@openuidev/react-lang";
import { z } from "zod/v4";
import { formatUnit, toUnit, type ResourceKind } from "./quantity";

// Quantities stay raw Kubernetes strings ("250m", "0.25", "0.5Gi"); the component parses them,
// so the model never has to convert units. Usage is nullable: null means "not available".
const RowSchema = z.object({
  name: z.string(),
  request: z.string().optional(),
  limit: z.string().optional(),
  usage: z.string().nullable().optional(),
  replicas: z.number().optional(),
});

export const ResourceAllocationSchema = z.object({
  resource: z.enum(["cpu", "memory"]),
  rows: z.array(RowSchema).default([]),
  title: z.string().optional(),
});

type Row = z.infer<typeof RowSchema>;

function cleanRows(raw: unknown): Row[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (r): r is Row => typeof r === "object" && r !== null && typeof (r as Row).name === "string",
  );
}

function Value({ raw, kind }: { raw: string | null | undefined; kind: ResourceKind }) {
  if (raw === null) return <span className="ks-na">n/a</span>;
  if (raw === undefined || raw === "") return <span className="ks-muted" title="Not set">—</span>;
  const v = toUnit(raw, kind);
  if (v === null)
    return (
      <span className="ks-invalid" title="Not a valid Kubernetes quantity">
        {raw}?
      </span>
    );
  return <span>{formatUnit(v, kind)}</span>;
}

/** Decided here from the numbers, so it shows whatever the model's summary says. */
function nearLimit({ usage, limit }: { usage: number | null; limit: number | null }): boolean {
  return usage !== null && limit !== null && limit > 0 && usage >= limit * 0.9;
}

function ResourceAllocationView({
  props,
}: {
  props: Partial<z.infer<typeof ResourceAllocationSchema>>;
}) {
  const kind: ResourceKind = props.resource === "memory" ? "memory" : "cpu";
  const rows = cleanRows(props.rows);
  const parsed = rows.map((r) => ({
    row: r,
    request: toUnit(r.request, kind),
    limit: toUnit(r.limit, kind),
    usage: r.usage === null ? null : toUnit(r.usage, kind),
    replicas: typeof r.replicas === "number" && r.replicas >= 0 ? r.replicas : 1,
  }));
  const max = Math.max(
    1,
    ...parsed.flatMap((p) => [p.request ?? 0, p.limit ?? 0, p.usage ?? 0]),
  );
  const pct = (v: number) => `${Math.min(100, (v / max) * 100)}%`;
  const totalRequest = parsed.reduce((s, p) => s + (p.request ?? 0) * p.replicas, 0);
  const anyReplicas = parsed.some((p) => p.replicas !== 1);
  const usageMissing = parsed.some((p) => p.row.usage === null);
  return (
    <div className="ks-panel ks-alloc" data-testid="ResourceAllocation">
      <div className="ks-panel-head">
        <span className="ks-panel-title">
          {props.title || (kind === "cpu" ? "CPU allocation" : "Memory allocation")}
        </span>
        <span className="ks-legend">
          <i className="ks-sw ks-sw-req" /> request <i className="ks-sw ks-sw-use" /> usage{" "}
          <i className="ks-sw ks-sw-lim" /> limit
        </span>
      </div>
      {rows.length === 0 ? (
        <div className="ks-empty">No workloads.</div>
      ) : (
        <div className="ks-alloc-rows">
          {parsed.map((p, i) => (
            <div key={`${p.row.name}-${i}`} className="ks-alloc-row">
              <div className="ks-alloc-name ks-mono" title={p.row.name}>
                {p.row.name}
                {p.replicas !== 1 && <span className="ks-muted"> ×{p.replicas}</span>}
              </div>
              <div className="ks-bar" aria-hidden>
                {p.request !== null && <div className="ks-bar-req" style={{ width: pct(p.request) }} />}
                {p.usage !== null && (
                  <div
                    className={nearLimit(p) ? "ks-bar-use ks-bar-hot" : "ks-bar-use"}
                    style={{ width: pct(p.usage) }}
                  />
                )}
                {p.limit !== null && <div className="ks-bar-lim" style={{ left: pct(p.limit) }} />}
              </div>
              <div className="ks-alloc-vals ks-mono">
                <Value raw={p.row.request} kind={kind} /> / <Value raw={p.row.usage} kind={kind} /> /{" "}
                <Value raw={p.row.limit} kind={kind} />
                {nearLimit(p) && <span className="ks-hot"> near limit</span>}
              </div>
            </div>
          ))}
        </div>
      )}
      <div className="ks-alloc-foot ks-mono">
        <span>
          Requests of the rows shown{anyReplicas ? " (× replicas)" : ""}: {formatUnit(totalRequest, kind)}
        </span>
        {usageMissing && <span className="ks-na">n/a: usage was not measured</span>}
      </div>
    </div>
  );
}

export const ResourceAllocation = defineComponent({
  name: "ResourceAllocation",
  props: ResourceAllocationSchema,
  description:
    "Per-workload bars of resource requests, limits and current usage for ONE resource " +
    "(cpu or memory). Pass quantities exactly as Kubernetes reports them (e.g. \"250m\", \"0.5\", " +
    "\"256Mi\", \"0.5Gi\"); the component parses units and adds up the rows shown. Set usage to null " +
    "when it was not measured (never 0), and leave out an absent request or limit. Set replicas so totals multiply per-pod requests. " +
    "Use two ResourceAllocation components for CPU and memory.",
  component: ResourceAllocationView,
});

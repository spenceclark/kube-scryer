// The arithmetic and text handling of the info panel, apart from React so that it can be tested.
import { formatUnit, toUnit, type ResourceKind } from "./quantity.ts";

export interface Amounts {
  usage?: string | null;
  request?: string;
  limit?: string;
  total?: string;
}

export interface Gauge {
  /** In the middle of the ring. */
  label: string;
  /** Percentages of the whole ring, null when not known. */
  used: number | null;
  requested: number | null;
  hot: boolean;
  lines: string[];
}

/** Usage and request as parts of the limit, or of a node's total, or else of the request. */
export function gauge(amounts: Amounts, kind: ResourceKind): Gauge {
  const usage = toUnit(amounts.usage, kind);
  const request = toUnit(amounts.request, kind);
  const limit = toUnit(amounts.limit, kind);
  const total = toUnit(amounts.total, kind);
  const ceiling = limit ?? total;
  const whole = ceiling ?? request;
  const part = (v: number | null) =>
    v === null || !whole || whole <= 0 ? null : Math.min(100, Math.max(0, (v / whole) * 100));
  const show = (v: number) => formatUnit(Math.abs(v) >= 100 ? Math.round(v) : v, kind);

  const lines = [usage === null ? "not measured" : `${show(usage)} in use`];
  if (request !== null) lines.push(`${show(request)} requested`);
  if (limit !== null) lines.push(`${show(limit)} limit`);
  else if (total !== null) lines.push(`${show(total)} in total`);
  else lines.push("no limit");

  let label = "n/a";
  if (usage !== null) label = whole ? `${Math.round((usage / whole) * 100)}%` : show(usage);
  return {
    label,
    used: part(usage),
    requested: ceiling === null ? null : part(request),
    hot: usage !== null && ceiling !== null && ceiling > 0 && usage >= ceiling * 0.9,
    lines,
  };
}

/** "app=web" in two parts. A label may have no value. */
export function splitLabel(label: string): { key: string; value: string } {
  const at = label.indexOf("=");
  return at < 0 ? { key: label, value: "" } : { key: label.slice(0, at), value: label.slice(at + 1) };
}

/** Pods of one workload differ only at the end of their names. */
export function shortName(kind: string, name: string): string {
  return /^pod$/i.test(kind) && name.length > 16 ? `…${name.slice(name.lastIndexOf("-") + 1)}` : name;
}

/** The question a click on a related item asks. */
export function question(kind: string, name: string, namespace: string | undefined): string {
  const inside = namespace && !/^(node|namespace|persistentvolume)$/i.test(kind) ? ` in ${namespace}` : "";
  return `Tell me about the ${kind} ${name}${inside}`;
}

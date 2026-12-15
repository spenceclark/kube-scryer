/**
 * Kubernetes resource quantity parsing (the subset KubeScryer needs).
 * CPU -> millicores, memory -> bytes. Returns null for anything unparseable, never NaN or 0.
 */

const BINARY: Record<string, number> = { Ki: 2 ** 10, Mi: 2 ** 20, Gi: 2 ** 30, Ti: 2 ** 40, Pi: 2 ** 50, Ei: 2 ** 60 };
const DECIMAL: Record<string, number> = { n: 1e-9, u: 1e-6, m: 1e-3, "": 1, k: 1e3, M: 1e6, G: 1e9, T: 1e12, P: 1e15, E: 1e18 };
const QUANTITY = /^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)(Ki|Mi|Gi|Ti|Pi|Ei|n|u|m|k|M|G|T|P|E)?$/;

/** Parse any Kubernetes quantity into its base unit (cores for CPU, bytes for memory). */
export function parseQuantity(raw: unknown): number | null {
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  if (typeof raw !== "string") return null;
  const match = QUANTITY.exec(raw.trim());
  if (!match) return null;
  const [, num, suffix = ""] = match;
  const factor = BINARY[suffix] ?? DECIMAL[suffix];
  const value = factor === undefined ? NaN : Number(num) * factor;
  return Number.isFinite(value) ? value : null;
}

export type ResourceKind = "cpu" | "memory";

/** Normalised value: millicores for CPU, MiB for memory. */
export function toUnit(raw: unknown, kind: ResourceKind): number | null {
  const base = parseQuantity(raw);
  if (base === null) return null;
  return kind === "cpu" ? base * 1000 : base / 2 ** 20;
}

export function formatUnit(value: number, kind: ResourceKind): string {
  if (kind === "cpu") return value >= 1000 ? `${trim(value / 1000)} cores` : `${trim(value)}m`;
  return value >= 1024 ? `${trim(value / 1024)} GiB` : `${trim(value)} MiB`;
}

function trim(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/\.?0+$/, "");
}

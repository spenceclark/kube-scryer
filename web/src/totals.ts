import type { Run } from "./api";

export type Total = {
  seconds: number;
  tokens: number;
  cost: number | null; // null when any of it has no known price
  atLeast: boolean; // a stopped run's last request is never reported, so it may have used more
  unmeasured: number; // runs that ended without reporting anything
};

/** Time, tokens and cost of some finished runs together. */
export function total(runs: Run[]): Total {
  const measured = runs.flatMap((r) => (r.usage ? [r.usage] : []));
  let cost: number | null = 0;
  for (const u of measured) cost = cost === null || u.cost_usd == null ? null : cost + u.cost_usd;
  return {
    seconds: runs.reduce((sum, r) => sum + (r.finished_at ?? r.started_at) - r.started_at, 0),
    tokens: measured.reduce((sum, u) => sum + u.input_tokens + u.output_tokens, 0),
    cost,
    atLeast: runs.some((r) => r.status !== "complete"),
    unmeasured: runs.length - measured.length,
  };
}

export function duration(seconds: number): string {
  if (seconds < 9.95) return `${seconds.toFixed(1)}s`;
  const whole = Math.round(seconds);
  return whole < 60 ? `${whole}s` : `${Math.floor(whole / 60)}m ${whole % 60}s`;
}

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

/** Most answers cost a few cents or less, so small amounts keep more decimals. */
export function dollars(amount: number): string {
  if (amount < 0.0001) return "under $0.0001";
  return `$${amount.toFixed(amount >= 0.1 ? 2 : amount >= 0.01 ? 3 : 4)}`;
}

/** "12s · 52.3K tokens · $0.029" */
export function summary(t: Total): string {
  const parts = [duration(t.seconds)];
  if (t.tokens > 0) {
    const least = t.atLeast ? "at least " : "";
    parts.push(`${least}${compact.format(t.tokens)} tokens`);
    if (t.cost !== null) parts.push(`${least}${dollars(t.cost)}`);
  }
  return parts.join(" · ");
}

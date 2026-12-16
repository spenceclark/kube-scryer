// What the inspector shows, worked out from what the server kept. No React, so it can be tested.

export type Step = {
  id: string;
  parent: string | null;
  name: string; // invoke_agent, chat, execute_tool or other
  started_at: number;
  ended_at: number | null;
  failed: boolean;
  attributes: Record<string, string | number | boolean>;
};
export type ModelRequest = {
  number: number;
  attempt: number;
  destination: string;
  model: string;
  started_at: number;
  ended_at: number | null;
  bytes: number | null;
  tool_result_bytes: number;
  outcome: "sent" | "answering" | "answered" | "refused" | "failed" | "cancelled" | "unknown";
  status: number | null;
  body: BodyState;
};
export type BodyState =
  | "not_captured"
  | "complete"
  | "partial"
  | "unavailable"
  | "cleared"
  | "expired"
  | "evicted";
export type Body = { state: BodyState; redacted: boolean; text: string | null };
export type InspectedRun = {
  run_id: string;
  started_at: number;
  ended_at: number | null;
  capture: boolean;
  expires_at: number | null;
  first_visual_ms: number | null;
  incomplete: string[];
  spans: Step[];
  requests: ModelRequest[];
  totals: {
    model_requests: number;
    tool_calls: number;
    input_tokens: number | null;
    cache_read_tokens: number | null;
    output_tokens: number | null;
    tokens_complete: boolean;
    read_bytes: number | null;
    result_bytes: number | null;
    reduction: number | null;
    submitted_bytes: number | null;
    submitted_complete: boolean;
    tool_result_bytes: number;
  };
};

export const UNKNOWN = "not known";

export function bytes(n: number | null): string {
  if (n === null) return UNKNOWN;
  if (n < 1000) return `${n} B`;
  return n < 1_000_000 ? `${(n / 1000).toFixed(1)} kB` : `${(n / 1_000_000).toFixed(2)} MB`;
}

/** A sum that may lack parts is a lower bound, and nothing known is not zero. */
export function atLeast(text: string, complete: boolean): string {
  return complete || text === UNKNOWN ? text : `at least ${text}`;
}

export function reduction(share: number | null): string {
  if (share === null) return UNKNOWN;
  if (share < 0) return `${(-share * 100).toFixed(0)}% larger`;
  // Never round up to "all of it".
  return `${(Math.floor(share * 1000) / 10).toFixed(1)}% smaller`;
}

export const OUTCOME: Record<ModelRequest["outcome"], string> = {
  sent: "waiting for an answer",
  answering: "answer arriving",
  answered: "answered",
  refused: "refused",
  failed: "failed to connect, or broke off",
  cancelled: "cancelled",
  unknown: "cut off; how it ended is not known",
};

export const NO_BODY: Partial<Record<BodyState, string>> = {
  not_captured: "Content not captured",
  unavailable: "Content could not be captured",
  cleared: "Captured content was cleared",
  expired: "Captured content has expired",
  evicted: "Captured content was dropped to make room for newer requests",
};

const DECISION: Record<string, string> = {
  not_shared: "blocked: not shared, see Settings",
  over_budget: "not made: lookup limit reached",
  failed: "failed",
};

/** The steps in the order they started, each with a name a person can read. */
export function steps(run: InspectedRun): { step: Step; label: string; note: string }[] {
  let request = 0;
  return run.spans
    .filter((s) => s.name === "chat" || s.name === "execute_tool")
    .sort((a, b) => a.started_at - b.started_at)
    .map((step) => {
      const a = step.attributes;
      if (step.name === "chat") {
        const attempts = Number(a["kubescryer.inference.attempts"] ?? 1);
        const tries = attempts > 1 ? `, ${attempts} attempts` : "";
        return { step, label: `Model request ${++request}${tries}`, note: step.failed ? "failed" : "" };
      }
      const kind = a["kubescryer.resource.kind"];
      const notes = [
        DECISION[String(a["kubescryer.policy.decision"])] ?? "",
        "kubescryer.payload.original_bytes" in a
          ? `${bytes(Number(a["kubescryer.payload.original_bytes"]))} read, ${bytes(Number(a["kubescryer.payload.projected_bytes"]))} given to the model`
          : "",
        "kubescryer.projection.selected_field_count" in a
          ? `fields chosen: ${a["kubescryer.projection.selected_field_count"]}`
          : "",
      ];
      const label = `Lookup: ${a["gen_ai.tool.name"] ?? "unknown tool"}${kind ? ` (${kind})` : ""}`;
      return { step, label, note: notes.filter(Boolean).join("; ") };
    });
}

/** Indented for reading. Text that is not whole JSON, such as a cut body, stays as it is. */
export function pretty(text: string): string | null {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return null;
  }
}

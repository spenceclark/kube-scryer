import { defineComponent } from "@openuidev/react-lang";
import { z } from "zod/v4";

// Status is a free string: real clusters report CrashLoopBackOff, ImagePullBackOff, Evicted,
// OOMKilled, ... An enum would reject them. Unknown values get a neutral style.
const PodSchema = z.object({
  name: z.string(),
  status: z.string(),
  ready: z.boolean().optional(),
  restarts: z.number().optional(),
  reason: z.string().optional(),
  owner: z.string().optional(),
  namespace: z.string().optional(),
  node: z.string().optional(),
});

export const PodGridSchema = z.object({
  pods: z.array(PodSchema).default([]),
  title: z.string().optional(),
});

type Pod = z.infer<typeof PodSchema>;
type Health = "ok" | "warn" | "bad" | "done" | "unknown";

const BAD = /crashloop|error|fail|backoff|oomkilled|evicted|errimage|invalidimage|createcontainer|terminat/i;

export function podHealth(pod: Partial<Pod>): Health {
  const status = typeof pod.status === "string" ? pod.status : "";
  if (BAD.test(status) || BAD.test(pod.reason ?? "")) return "bad";
  if (/^(succeeded|completed)$/i.test(status)) return "done";
  if (/^running$/i.test(status)) return pod.ready === false ? "warn" : "ok";
  if (/pending|containercreating|init|unschedulable|notready/i.test(status)) return "warn";
  return "unknown";
}

const LABEL: Record<Health, string> = {
  ok: "Ready",
  warn: "Not ready",
  bad: "Failing",
  done: "Completed",
  unknown: "Unknown",
};

/** Items may be partial while streaming: drop anything without a usable name. */
function cleanPods(raw: unknown): Pod[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (p): p is Pod => typeof p === "object" && p !== null && typeof (p as Pod).name === "string",
  );
}

function PodGridView({ props }: { props: Partial<z.infer<typeof PodGridSchema>> }) {
  const pods = cleanPods(props.pods);
  const groups = new Map<string, Pod[]>();
  for (const pod of pods) {
    // Two namespaces can each have a workload called "api": keep them apart.
    const key = [pod.namespace, pod.owner].filter((part) => typeof part === "string" && part).join(" / ");
    groups.set(key, [...(groups.get(key) ?? []), pod]);
  }
  const ready = pods.filter((p) => podHealth(p) === "ok").length;
  return (
    <div className="ks-panel ks-podgrid" data-testid="PodGrid">
      <div className="ks-panel-head">
        <span className="ks-panel-title">{props.title || "Pods"}</span>
        <span className="ks-mono ks-muted">
          {ready}/{pods.length} ready
        </span>
      </div>
      {pods.length === 0 ? (
        <div className="ks-empty">No pods.</div>
      ) : (
        [...groups.entries()].map(([owner, list]) => (
          <div key={owner || "_"} className="ks-podgroup">
            {owner && (
              <div className="ks-podgroup-head">
                <span className="ks-mono">{owner}</span>
                <span className="ks-muted ks-mono">
                  {list.filter((p) => podHealth(p) === "ok").length}/{list.length}
                </span>
              </div>
            )}
            <div className="ks-tiles">
              {list.map((pod, i) => {
                const health = podHealth(pod);
                const detail = [
                  // Colour alone must not carry "not ready".
                  health === "warn" && /^running$/i.test(pod.status ?? "")
                    ? `${pod.status}, not ready`
                    : pod.status,
                  pod.reason,
                  typeof pod.restarts === "number" && pod.restarts > 0
                    ? `${pod.restarts} restart${pod.restarts === 1 ? "" : "s"}`
                    : "",
                  pod.node,
                ]
                  .filter(Boolean)
                  .join(" · ");
                return (
                  <div
                    key={`${pod.name}-${i}`}
                    className={`ks-tile ks-${health}`}
                    title={`${pod.name}\n${LABEL[health]}${detail ? ` · ${detail}` : ""}`}
                  >
                    <span className="ks-dot" aria-hidden />
                    <span className="ks-tile-name ks-mono">{pod.name}</span>
                    <span className="ks-tile-detail">{detail || LABEL[health]}</span>
                  </div>
                );
              })}
            </div>
          </div>
        ))
      )}
    </div>
  );
}

export const PodGrid = defineComponent({
  name: "PodGrid",
  props: PodGridSchema,
  description:
    "Grid of pod tiles coloured by health (ready, not ready, failing, completed), grouped by owner " +
    "workload. Use for replica health and pod status questions. Pass every pod from the tool " +
    "result with its real status string (e.g. Running, Pending, CrashLoopBackOff), ready flag, " +
    "restarts, reason, owner workload, and namespace when several are shown; never invent pods.",
  component: PodGridView,
});

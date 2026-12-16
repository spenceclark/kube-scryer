// What counts as healthy is decided here, from the cluster's own words, so an answer cannot show a
// broken pod in green whatever the model writes next to it.

export type Health = "ok" | "warn" | "bad" | "done" | "unknown";

const BAD = /crashloop|error|fail|backoff|oomkilled|evicted|errimage|invalidimage|createcontainer|terminat/i;
const WARN =
  /pending|containercreating|\binit|podinitializing|unschedulable|not ?ready|short of|stuck|updating|cordoned|pressure|degraded/i;
const DONE = /^(succeeded|completed?)$/i;
const OK = /^(running|ready|healthy|active|bound|available|scheduled)$/i;

export function podHealth(pod: { status?: string; ready?: boolean; reason?: string }): Health {
  const status = typeof pod.status === "string" ? pod.status : "";
  if (BAD.test(status) || BAD.test(pod.reason ?? "")) return "bad";
  if (DONE.test(status)) return "done";
  if (/^running$/i.test(status)) return pod.ready === false ? "warn" : "ok";
  return WARN.test(status) ? "warn" : "unknown";
}

function wordHealth(status: string): Health {
  if (BAD.test(status)) return "bad";
  if (WARN.test(status)) return "warn";
  if (DONE.test(status)) return "done";
  return OK.test(status) ? "ok" : "unknown";
}

const HEALTHS: readonly unknown[] = ["ok", "warn", "bad", "done", "unknown"];

/** The colour of a whole item. `claimed` comes through the model, so it can only make it worse. */
export function itemHealth(status: unknown, claimed: unknown, failedCondition: boolean): Health {
  const seen = wordHealth(typeof status === "string" ? status.trim() : "");
  const said = HEALTHS.includes(claimed) ? (claimed as Health) : seen;
  if (seen === "bad" || said === "bad") return "bad";
  if (seen === "warn" || said === "warn") return "warn";
  if (failedCondition && said !== "done") return "warn";
  return said === "ok" && seen !== "ok" ? "unknown" : said; // green needs a status known to be good
}

/** "1/3" is bad news and "3/3" good; a restart or a failure is bad news; other numbers are neither. */
export function statHealth(title: unknown, value: unknown): Health {
  const text = String(value ?? "");
  const ratio = /^(\d+)\s*\/\s*(\d+)$/.exec(text);
  if (ratio) {
    const [have, want] = [Number(ratio[1]), Number(ratio[2])];
    if (want === 0) return "unknown";
    return have >= want ? "ok" : have === 0 ? "bad" : "warn";
  }
  return /restart|fail/i.test(String(title)) && Number(text) > 0 ? "bad" : "unknown";
}

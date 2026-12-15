import { useThread, useThreadList } from "@openuidev/react-headless";
import { useEffect, useMemo, useState } from "react";
import { request, type ClusterInfo, type Run } from "./api";
import { ChatMenu } from "./ChatMenu";
import { droppedParts } from "./dropped";
import { useAskInNewThread, useMeta } from "./meta";
import { ALL, setScope, useScope } from "./scope";

function useClusterInfo(context: string) {
  const [state, setState] = useState<{ info?: ClusterInfo; problem?: string }>({});
  useEffect(() => {
    setState({});
    if (!context) return;
    let stale = false;
    const show = (next: typeof state) => !stale && setState(next);
    request<ClusterInfo>("GET", `/api/clusters/${encodeURIComponent(context)}`)
      .then((info) => show({ info }))
      .catch((e: unknown) => show({ problem: e instanceof Error ? e.message : "Unreachable" }));
    return () => {
      stale = true;
    };
  }, [context]);
  return state;
}

/** Context and namespace: application controls, never the model's decision. */
export function ScopeControl() {
  const { meta } = useMeta();
  const scope = useScope();
  const selectedThreadId = useThreadList((s) => s.selectedThreadId);
  const switchToNewThread = useThreadList((s) => s.switchToNewThread);
  const { info, problem } = useClusterInfo(scope.context);

  const change = (context: string, namespace: string) => {
    setScope({ context, namespace });
    // A scope change never re-scopes an existing conversation: it starts a new one.
    if (selectedThreadId) switchToNewThread();
  };
  const names = info?.namespaces ?? [];
  const known = scope.namespace === ALL || names.some((n) => n.name === scope.namespace);
  return (
    <div className="ks-scope">
      <select
        aria-label="Cluster context"
        value={scope.context}
        onChange={(e) => change(e.target.value, ALL)}
      >
        {meta?.contexts.length === 0 && <option value="">No clusters</option>}
        {meta?.contexts.map((c) => <option key={c}>{c}</option>)}
      </select>
      <select
        aria-label="Namespace"
        value={scope.namespace}
        onChange={(e) => change(scope.context, e.target.value)}
      >
        <option value={ALL}>All namespaces</option>
        {!known && <option>{scope.namespace}</option>}
        {names.map((n) => (
          <option key={n.name} value={n.name} disabled={!n.readable}>
            {n.name}
            {n.readable ? "" : " (no access)"}
          </option>
        ))}
      </select>
      {problem && (
        <span className="ks-warn-text" title={problem}>
          ⚠ {problem}
        </span>
      )}
      {info && info.excess.length > 0 && (
        <details className="ks-warnings ks-excess">
          <summary>⚠ More access than needed</summary>
          <ul>
            <li>This identity can also: {info.excess.slice(0, 8).join("; ")}.</li>
            <li>
              KubeScryer changes nothing and never shows Secret values, but a read-only identity is
              safer. See{" "}
              <code>kubescryer identity create</code>.
            </li>
          </ul>
        </details>
      )}
    </div>
  );
}

const clock = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

const ENDED: Record<Run["status"], string> = {
  running: "",
  complete: "",
  partial: "Stopped early: incomplete",
  error: "Failed: incomplete",
};

/** What was read, when, and what is missing. Comes from the backend, not from the model. */
export function Provenance() {
  const { meta } = useMeta();
  const id = useThreadList((s) => s.selectedThreadId);
  const isRunning = useThread((s) => s.isRunning);
  const messages = useThread((s) => s.messages);
  const dropped = useMemo(
    () =>
      isRunning
        ? []
        : messages.flatMap((m) =>
            m.role === "assistant" && typeof m.content === "string" ? droppedParts(m.content) : [],
          ),
    [isRunning, messages],
  );
  const entry = id ? meta?.threads[id] : undefined;
  const last = entry?.runs.at(-1);
  if (!entry || !last || isRunning) return null;
  const warnings = [...last.warnings];
  if (dropped.length > 0) {
    warnings.push(`Parts of this answer could not be displayed: ${dropped.join(", ")}`);
  }
  return (
    <div className="ks-provenance">
      <span>Snapshot from {clock(last.started_at)}</span>
      {ENDED[last.status] && <span className="ks-warn-text">{ENDED[last.status]}</span>}
      {warnings.length > 0 && (
        <details className="ks-warnings">
          <summary>⚠ Incomplete ({warnings.length})</summary>
          <ul>
            {warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

export function ThreadActions() {
  const { meta, act } = useMeta();
  const id = useThreadList((s) => s.selectedThreadId);
  const isRunning = useThread((s) => s.isRunning);
  const messages = useThread((s) => s.messages);
  const ask = useAskInNewThread();
  const info = id ? meta?.threads[id]?.thread : undefined;
  const question = messages.find((m) => m.role === "user")?.content;
  if (!id || !info || typeof question !== "string") return null;

  const pinned = meta?.pins.some((p) => p.prompt === question);
  const move = (project: string) =>
    act("POST", `/api/threads/${id}/project`, { project_id: project || null });
  const pin = () =>
    act("POST", "/api/pins", {
      title: question.slice(0, 60),
      prompt: question,
      project_id: info.project_id,
    });
  return (
    <div className="ks-actions">
      <select
        aria-label="Project"
        value={info.project_id ?? ""}
        onChange={(e) => void move(e.target.value)}
      >
        <option value="">No project</option>
        {meta?.projects.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </select>
      <button className="ks-button" disabled={pinned} onClick={() => void pin()}>
        {pinned ? "Pinned" : "Pin"}
      </button>
      <button
        className="ks-button"
        disabled={isRunning}
        title="Ask this again as a new conversation with fresh data. This one is kept."
        onClick={() => void ask(question, id)}
      >
        Run again
      </button>
      <ChatMenu id={id} title={info.title} />
    </div>
  );
}

import { useThread, useThreadList } from "@openuidev/react-headless";
import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { request } from "./api";
import {
  atLeast,
  bytes,
  NO_BODY,
  OUTCOME,
  pretty,
  reduction,
  steps,
  UNKNOWN,
  type Body,
  type InspectedRun,
  type ModelRequest,
} from "./inspected";
import { useAskInNewThread, useMeta } from "./meta";
import { askedAt, captureNext, useCaptureNext, useScope } from "./scope";
import { duration } from "./totals";
import "./inspector.css";

const count = (n: number | null) => (n === null ? UNKNOWN : n.toLocaleString("en"));
const took = (from: number, to: number | null) => (to ? duration(to - from) : "running");
const time = (seconds: number) =>
  new Date(seconds * 1000).toLocaleTimeString(undefined, { timeStyle: "short" });

// What counts as the first useful visual: data, not a heading or a line of text.
const VISUAL =
  ".ks-sections :is(.ks-panel, tbody tr, svg.recharts-surface, [class*='entity-list'], [class*='list-block'], [class*='tag-block'])";

/** Tells the server when the first data of an answer was on screen. Only the browser knows. */
function useFirstVisual(threadId: string | null, running: boolean) {
  useEffect(() => {
    if (!threadId || !running) return;
    const before = document.querySelectorAll(VISUAL).length;
    const observer = new MutationObserver(() => {
      if (document.querySelectorAll(VISUAL).length <= before) return;
      observer.disconnect();
      requestAnimationFrame(() => {
        const ms = Math.round(performance.now() - askedAt());
        const url = `/api/inspector/${encodeURIComponent(threadId)}/first-visual`;
        request("POST", url, { ms }).catch(() => undefined); // only a number is lost
      });
    });
    observer.observe(document.body, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [threadId, running]);
}

/** The header button and its panel. Nothing here comes from the model or calls it. */
export function Inspector() {
  const { meta } = useMeta();
  return meta?.settings?.inspector ? <InspectorOn /> : null;
}

function InspectorOn() {
  const [open, setOpen] = useState(false);
  const capturing = useCaptureNext();
  const threadId = useThreadList((s) => s.selectedThreadId) ?? null;
  const running = useThread((s) => s.isRunning);
  const { context } = useScope();
  useFirstVisual(threadId, running);
  useEffect(() => {
    // Captured content belongs to the cluster it came from.
    if (!context) return;
    const url = `/api/inspector?keep_context=${encodeURIComponent(context)}`;
    request("DELETE", url).catch(() => undefined);
  }, [context]);
  return (
    <>
      <button
        className={`ks-button${capturing ? " ks-capturing" : ""}`}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {capturing ? "Inspector: capturing next" : "Inspector"}
      </button>
      {open &&
        // Outside the page's own layers, or the question box would cover it.
        createPortal(
          <Panel threadId={threadId} running={running} close={() => setOpen(false)} />,
          document.body,
        )}
    </>
  );
}

type PanelProps = { threadId: string | null; running: boolean; close: () => void };

function Panel({ threadId, running, close }: PanelProps) {
  const { meta } = useMeta();
  const capturing = useCaptureNext();
  const [runs, setRuns] = useState<InspectedRun[]>([]);
  const [chosen, setChosen] = useState("");
  const [problem, setProblem] = useState("");
  const load = useCallback(async () => {
    if (!threadId) return setRuns([]);
    try {
      setRuns(await request("GET", `/api/inspector/${encodeURIComponent(threadId)}`));
      setProblem("");
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "The server is not answering");
    }
  }, [threadId]);
  useEffect(() => {
    void load();
    // While answering, and slowly afterwards, because captured content expires.
    const timer = setInterval(() => void load(), running ? 1000 : 15_000);
    return () => clearInterval(timer);
  }, [load, running]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close]);

  const run = runs.find((r) => r.run_id === chosen) ?? runs.at(-1);
  return (
    <aside className="ks-inspector" aria-label="Inspector">
      <div className="ks-inspector-title">
        <h2>Inspector</h2>
        <button className="ks-button" onClick={close}>
          Close
        </button>
      </div>
      <label className="ks-inspector-ask">
        <input
          type="checkbox"
          checked={capturing}
          onChange={(e) => captureNext(e.target.checked)}
        />
        <span>
          Capture the content of the next question
          <small>
            Keeps a copy of everything sent to {meta?.model}, in memory only. It can hold sensitive
            data from your cluster. It is deleted 15 minutes after the answer, or when you switch
            clusters, turn the inspector off or stop KubeScryer.
          </small>
        </span>
      </label>
      {problem && <p className="ks-warn-text">{problem}</p>}
      {runs.length > 1 && (
        <select
          className="ks-field"
          aria-label="Answer"
          value={run?.run_id}
          onChange={(e) => setChosen(e.target.value)}
        >
          {runs.map((r, i) => (
            <option key={r.run_id} value={r.run_id}>
              Answer {i + 1}, {time(r.started_at)}
            </option>
          ))}
        </select>
      )}
      {run && threadId ? (
        <RunView key={run.run_id} threadId={threadId} run={run} running={running} reload={load} />
      ) : (
        <p>
          Nothing recorded for this chat. Records start with the next question, and are gone when
          KubeScryer stops.
        </p>
      )}
    </aside>
  );
}

type RunProps = {
  threadId: string;
  run: InspectedRun;
  running: boolean;
  reload: () => Promise<void>;
};

function RunView({ threadId, run, running, reload }: RunProps) {
  const t = run.totals;
  const ask = useAskInNewThread();
  const messages = useThread((s) => s.messages);
  const question = messages.find((m) => m.role === "user")?.content;
  const url = `/api/inspector/${encodeURIComponent(threadId)}/${run.run_id}`;
  const kept = run.requests.some((r) => !NO_BODY[r.body]);
  const tokens = (n: number | null) => atLeast(count(n), t.tokens_complete);
  const clear = async () => {
    await request("DELETE", `${url}/bodies`).catch(() => undefined);
    await reload();
  };
  const again = () => {
    captureNext(true);
    if (typeof question === "string") void ask(question, threadId);
  };
  return (
    <>
      {run.incomplete.map((text) => (
        <p key={text} className="ks-warn-text">
          ⚠ {text}
        </p>
      ))}
      <h3>Summary</h3>
      <table>
        <tbody>
          <Row name="Sent to" value={[...new Set(run.requests.map((r) => r.destination))].join(", ") || UNKNOWN}>
            A hosted model means this data left your computer.
          </Row>
          <Row name="Duration" value={took(run.started_at, run.ended_at)} />
          <Row
            name="First data on screen"
            value={run.first_visual_ms === null ? UNKNOWN : duration(run.first_visual_ms / 1000)}
          />
          <Row name="Model requests" value={count(t.model_requests)} />
          <Row name="Lookups" value={count(t.tool_calls)} />
          <Row name="Input tokens" value={tokens(t.input_tokens)}>
            {t.cache_read_tokens ? `${count(t.cache_read_tokens)} of them from cache` : ""}
          </Row>
          <Row name="Output tokens" value={tokens(t.output_tokens)} />
        </tbody>
      </table>

      <h3>Steps</h3>
      <table>
        <tbody>
          {steps(run).map(({ step, label, note }) => (
            <Row key={step.id} name={label} value={took(step.started_at, step.ended_at)}>
              {note}
            </Row>
          ))}
        </tbody>
      </table>

      <h3>Data sent</h3>
      <table>
        <tbody>
          <Row name="Read from the cluster" value={bytes(t.read_bytes)}>
            JSON from the Kubernetes API, or from its MCP server, which shortens lists itself.
          </Row>
          <Row name="Given to the model" value={bytes(t.result_bytes)}>
            The results of the same lookups.
          </Row>
          <Row name="Difference" value={reduction(t.reduction)} />
          <Row
            name="Total sent in all requests"
            value={atLeast(bytes(t.submitted_bytes), t.submitted_complete)}
          >
            Every request repeats the instructions, the tool descriptions and the whole chat so far,
            so this is much more than the results alone.
          </Row>
          <Row name="Of which lookup results, repeats included" value={`about ${bytes(t.tool_result_bytes)}`}>
            An estimate. Answers in the chat history can hold cluster data too, and are not counted.
          </Row>
        </tbody>
      </table>

      <h3>Requests to the model</h3>
      {run.requests.map((r) => (
        <RequestView key={r.number} url={`${url}/requests/${r.number}`} request={r} />
      ))}
      <p>
        This is what KubeScryer handed to the network. It does not show what the provider received,
        kept or passed on.
      </p>
      {run.capture && run.expires_at && kept && (
        <p>Captured content is in memory only, until {time(run.expires_at)}.</p>
      )}
      <div className="ks-inspector-actions">
        {kept && (
          <button className="ks-button" onClick={() => void clear()}>
            Clear captured content
          </button>
        )}
        {!kept && typeof question === "string" && (
          <button
            className="ks-button"
            disabled={running}
            title="Asks the chat's first question again in a new chat. It reads fresh data and uses tokens."
            onClick={again}
          >
            Run again and capture
          </button>
        )}
      </div>
    </>
  );
}

function Row({ name, value, children }: { name: string; value: string; children?: string }) {
  return (
    <tr>
      <td>
        {name}
        {children && <small>{children}</small>}
      </td>
      <td>{value}</td>
    </tr>
  );
}

function RequestView({ url, request: r }: { url: string; request: ModelRequest }) {
  const [body, setBody] = useState<Body | null>(null);
  const [exact, setExact] = useState(false);
  const missing = NO_BODY[body?.state ?? r.body] ?? NO_BODY[r.body];
  const show = async () => {
    if (body) return setBody(null);
    setBody(await request<Body>("GET", url).catch(() => null));
  };
  const formatted = body?.text ? pretty(body.text) : null;
  return (
    <div className="ks-inspector-request">
      <div>
        <strong>
          Request {r.number}
          {r.attempt > 1 && ` (attempt ${r.attempt})`}
        </strong>
        <span>{bytes(r.bytes)}</span>
      </div>
      <p>
        {r.model} at {r.destination}, {OUTCOME[r.outcome]}
        {r.status ? ` (HTTP ${r.status})` : ""}, {took(r.started_at, r.ended_at)}
      </p>
      {missing ? (
        <p>{missing}</p>
      ) : (
        <button className="ks-link" onClick={() => void show()}>
          {body ? "Hide content" : "Show content"}
        </button>
      )}
      {!missing && body?.text != null && (
        <>
          <p>
            {body.state === "partial" && "Only the beginning was kept. "}
            {body.redacted && "An access token was replaced by [redacted]. "}
            {formatted && !exact ? "Formatted for reading. " : body.redacted ? "Otherwise exactly as sent. " : "Exactly as sent. "}
            {formatted && (
              <button className="ks-link" onClick={() => setExact(!exact)}>
                {exact ? "Format" : "Show as sent"}
              </button>
            )}
          </p>
          <pre className="ks-inspector-body">{formatted && !exact ? formatted : body.text}</pre>
        </>
      )}
    </div>
  );
}

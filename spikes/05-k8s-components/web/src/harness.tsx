// Component harness: renders hand-authored and model-generated programs with the extended
// library, checks them, and replays every streaming prefix. Results land on window.__results.
import { Component, useEffect, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { Renderer } from "@openuidev/react-lang";
import "@openuidev/react-ui/styles/index.css";
import "./k8s/k8s.css";
import "./harness.css";
import { CASES, type Case } from "./cases";
import { library, stockLibrary } from "./library";
import logo from "../../../../assets/logo-mark.png";

declare global {
  interface Window {
    __results?: Record<string, unknown>;
    __xss?: number;
  }
}

class Boundary extends Component<{ children: ReactNode; onCatch: (e: unknown) => void }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: unknown) {
    this.props.onCatch(error);
  }
  render() {
    return this.state.failed ? <div className="h-crash">Render crashed (caught)</div> : this.props.children;
  }
}

interface CaseResult {
  id: string;
  errors: string[];
  crashes: number;
  missingText: string[];
  presentRejected: string[];
  missingComponents: string[];
  pass: boolean;
}

function CaseView({ c, stock, onResult }: { c: Case; stock: boolean; onResult: (r: CaseResult) => void }) {
  const [errors, setErrors] = useState<string[]>([]);
  const [crashes, setCrashes] = useState(0);
  const id = `case-${c.id}${stock ? "-stock" : ""}`;
  useEffect(() => {
    const t = setTimeout(() => {
      const el = document.getElementById(id);
      const text = el?.textContent ?? "";
      const missingText = (c.expectText ?? []).filter((s) => !text.includes(s));
      const presentRejected = (c.rejectText ?? []).filter((s) => text.includes(s));
      const missingComponents = (c.expectComponents ?? []).filter(
        (n) => !el?.querySelector(`[data-testid="${n}"]`),
      );
      const errorsOk = c.expectErrors === undefined || (errors.length > 0) === c.expectErrors;
      onResult({
        id: c.id,
        errors,
        crashes,
        missingText,
        presentRejected,
        missingComponents,
        pass: crashes === 0 && errorsOk && !missingText.length && !presentRejected.length && !missingComponents.length,
      });
    }, 400);
    return () => clearTimeout(t);
  }, [errors, crashes]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <section className="h-case" id={id}>
      <h2>
        {c.title} <code>{c.id}</code>
      </h2>
      <Boundary onCatch={() => setCrashes((n) => n + 1)}>
        <Renderer
          response={c.program}
          library={stock ? stockLibrary : library}
          isStreaming={false}
          onError={(errs) => setErrors(errs.map((e) => `${e.code ?? ""} ${e.message}`.trim()))}
        />
      </Boundary>
      {errors.length > 0 && (
        <ul className="h-errors">
          {errors.map((e, i) => (
            <li key={i}>{e}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Render every streaming prefix (each line end plus every 5th character) and count crashes. */
interface SweepResult {
  prefixes: number;
  crashes: number;
  consoleErrors: number;
  errorAt: { n: number; tail: string; msg: string }[];
}

async function prefixSweep(cases: Case[]): Promise<Record<string, SweepResult>> {
  const out: Record<string, SweepResult> = {};
  let current = 0;
  let currentProgram = "";
  const host = document.createElement("div");
  host.style.cssText = "position:absolute;left:-10000px;width:900px";
  document.body.appendChild(host);
  const root = createRoot(host);
  const origError = console.error;
  for (const c of cases) {
    let crashes = 0;
    let consoleErrors = 0;
    const errorAt: SweepResult["errorAt"] = [];
    console.error = (...a: unknown[]) => {
      consoleErrors++;
      const msg = String(a[0]).slice(0, 80);
      errorAt.push({ n: current, tail: currentProgram.slice(Math.max(0, current - 40), current), msg });
      origError(...a);
    };
    const cuts = new Set<number>();
    for (let i = 1; i <= c.program.length; i += 5) cuts.add(i);
    for (let i = 0; i < c.program.length; i++) if (c.program[i] === "\n") cuts.add(i);
    cuts.add(c.program.length);
    for (const n of [...cuts].sort((a, b) => a - b)) {
      current = n;
      currentProgram = c.program;
      flushSync(() =>
        root.render(
          <Boundary key={n} onCatch={() => crashes++}>
            <Renderer response={c.program.slice(0, n)} library={library} isStreaming />
          </Boundary>,
        ),
      );
      // Yield like a real stream does between chunks; a tight synchronous loop of
      // flushSync renders trips React's nested-update guard on its own.
      await new Promise((r) => setTimeout(r, 0));
    }
    console.error = origError;
    out[c.id] = { prefixes: cuts.size, crashes, consoleErrors, errorAt };
  }
  root.unmount();
  host.remove();
  return out;
}

function App() {
  const params = new URLSearchParams(location.search);
  const stock = params.get("lib") === "stock";
  const [extra, setExtra] = useState<Case[]>([]);
  const [results, setResults] = useState<Record<string, CaseResult>>({});
  const [sweep, setSweep] = useState<Record<string, SweepResult> | null>(null);

  // ?generated=a,b loads model programs from /generated/<id>.oui (written by server/generate.py).
  useEffect(() => {
    const ids = params.get("generated")?.split(",").filter(Boolean) ?? [];
    void Promise.all(
      ids.map(async (id) => ({ id, title: `Generated: ${id}`, program: await (await fetch(`/generated/${id}.oui`)).text() })),
    ).then(setExtra);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const only = params.get("only")?.split(",");
  const cases = [...(params.has("generated") ? [] : CASES), ...extra].filter((c) => !only || only.includes(c.id));
  useEffect(() => {
    if (params.get("sweep") !== "1" || cases.length === 0) return;
    const t = setTimeout(() => void prefixSweep(cases).then(setSweep), 600);
    return () => clearTimeout(t);
  }, [cases.length]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    window.__results = { cases: results, sweep, xss: window.__xss ?? 0, done: Object.keys(results).length === cases.length && (params.get("sweep") !== "1" || sweep !== null) };
  }, [results, sweep, cases.length]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <main className="h-main">
      <header className="h-header">
        <img src={logo} alt="" />
        <h1>KubeScryer component harness</h1>
        <span>{stock ? "stock library" : "stock + Kubernetes library"}</span>
      </header>
      {cases.map((c) => (
        <CaseView key={c.id} c={c} stock={stock} onResult={(r) => setResults((prev) => ({ ...prev, [r.id]: r }))} />
      ))}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);

import { createContext, useContext, useEffect, useRef, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { useThread, useThreadList } from "@openuidev/react-headless";
import { AgentInterface, SidebarItem, agUIAdapter, fetchLLM, restStorage } from "@openuidev/react-ui";
import { openuiChatLibrary } from "@openuidev/react-ui/genui-lib";
import "@openuidev/react-ui/styles/index.css";
import "./styles.css";
import { post, useMeta, type Meta } from "./meta";
import { getScope, scopedFetch, setScope, useScope } from "./scope";

const llm = fetchLLM({ url: "/api/chat", streamAdapter: agUIAdapter(), fetch: scopedFetch });
const storage = restStorage({ baseUrl: "/api/threads", fetch: scopedFetch });

const MetaContext = createContext<{ meta: Meta; reload: () => Promise<void> } | null>(null);
const useMetaContext = () => useContext(MetaContext)!;

function MetaProvider({ children }: { children: ReactNode }) {
  const value = useMeta(null);
  return <MetaContext.Provider value={value}>{children}</MetaContext.Provider>;
}

/** Reload app metadata whenever a run ends or the thread list changes. */
function MetaRefresher() {
  const { reload } = useMetaContext();
  const isRunning = useThread((s) => s.isRunning);
  const threadCount = useThreadList((s) => s.threads.length);
  useEffect(() => {
    if (!isRunning) void reload();
  }, [isRunning, threadCount, reload]);
  return null;
}

/** Ask a question in a fresh thread under the currently selected scope. */
function useAskInNewThread() {
  const switchToNewThread = useThreadList((s) => s.switchToNewThread);
  const processMessage = useThread((s) => s.processMessage);
  return async (prompt: string) => {
    switchToNewThread();
    await processMessage({ role: "user", content: prompt });
  };
}

function Sidebar() {
  const { meta, reload } = useMetaContext();
  const threads = useThreadList((s) => s.threads);
  const selectedThreadId = useThreadList((s) => s.selectedThreadId);
  const selectThread = useThreadList((s) => s.selectThread);
  const loadThreads = useThreadList((s) => s.loadThreads);
  const ask = useAskInNewThread();

  // The stock sidebar loads the thread list on mount; a replacement sidebar must do it too.
  useEffect(() => {
    loadThreads();
  }, [loadThreads]);

  const open = (id: string) => {
    const bound = meta.threads[id];
    // Opening a conversation switches the scope control to that conversation's binding.
    if (bound) setScope({ context: bound.context, namespace: bound.namespace });
    selectThread(id);
  };
  const row = (t: { id: string; title: string }) => {
    const m = meta.threads[t.id];
    return (
      <SidebarItem
        key={t.id}
        selected={t.id === selectedThreadId}
        onClick={() => open(t.id)}
        trailing={m ? <span className="ks-scope-tag">{m.namespace}</span> : null}
      >
        {m?.rerunOf ? "↻ " : ""}
        {t.title}
      </SidebarItem>
    );
  };
  const addProject = async () => {
    const name = window.prompt("Project name");
    if (name) {
      await post("/api/projects", { name });
      await reload();
    }
  };

  return (
    <>
      <MetaRefresher />
      <AgentInterface.SidebarHeader />
      <AgentInterface.NewChatButton />
      <AgentInterface.SidebarContent>
        <div className="ks-heading">Pinned</div>
        {meta.pins.map((p) => (
          <SidebarItem key={p.id} onClick={() => void ask(p.prompt)} trailing={<span className="ks-run">Run ▸</span>}>
            {p.title}
          </SidebarItem>
        ))}
        <div className="ks-heading">
          Projects <button className="ks-link" onClick={() => void addProject()}>+ new</button>
        </div>
        {meta.projects.map((p) => (
          <div key={p.id} className="ks-project">
            <div className="ks-project-name">▾ {p.name}</div>
            {threads.filter((t) => meta.threads[t.id]?.projectId === p.id).map(row)}
          </div>
        ))}
        <div className="ks-heading">Recent</div>
        {threads.filter((t) => !meta.threads[t.id]?.projectId).map(row)}
      </AgentInterface.SidebarContent>
    </>
  );
}

function ScopeControl() {
  const { meta } = useMetaContext();
  const scope = useScope();
  const selectedThreadId = useThreadList((s) => s.selectedThreadId);
  const switchToNewThread = useThreadList((s) => s.switchToNewThread);
  const change = (context: string, namespace: string) => {
    setScope({ context, namespace });
    // A scope change never silently re-scopes an existing conversation: it starts a new one.
    if (selectedThreadId) switchToNewThread();
  };
  return (
    <div className="ks-scope">
      <label>
        Context{" "}
        <select value={scope.context} onChange={(e) => change(e.target.value, "All")}>
          {Object.keys(meta.contexts).map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      <label>
        Namespace{" "}
        <select value={scope.namespace} onChange={(e) => change(scope.context, e.target.value)}>
          {(meta.contexts[scope.context] ?? []).map((n) => (
            <option key={n}>{n}</option>
          ))}
        </select>
      </label>
    </div>
  );
}

function ThreadActions() {
  const { meta, reload } = useMetaContext();
  const selectedThreadId = useThreadList((s) => s.selectedThreadId);
  const messages = useThread((s) => s.messages);
  const ask = useAskInNewThread();
  const pendingRerunOf = useRef<string | null>(null);

  // Record which thread a re-run came from once its new thread exists.
  useEffect(() => {
    const original = pendingRerunOf.current;
    if (original && selectedThreadId && selectedThreadId !== original) {
      pendingRerunOf.current = null;
      void post(`/api/threads/${selectedThreadId}/rerun-of`, { original_id: original }).then(reload);
    }
  }, [selectedThreadId, reload]);

  if (!selectedThreadId) return null;
  const m = meta.threads[selectedThreadId];
  const firstQuestion = messages.find((x) => x.role === "user")?.content;
  const lastRun = m?.runs.at(-1);
  const observed = lastRun?.observed_at ? new Date(lastRun.observed_at * 1000).toISOString().slice(11, 19) : "–";

  const rerun = async () => {
    if (typeof firstQuestion !== "string") return;
    pendingRerunOf.current = selectedThreadId;
    await ask(firstQuestion);
  };
  const pin = async () => {
    if (typeof firstQuestion !== "string") return;
    await post("/api/pins", { title: firstQuestion.slice(0, 40), prompt: firstQuestion, project_id: m?.projectId });
    await reload();
  };
  const move = async (projectId: string) => {
    await post(`/api/threads/${selectedThreadId}/project`, { project_id: projectId || null });
    await reload();
  };

  return (
    <div className="ks-actions">
      <span className="ks-provenance" title="Snapshot: replayed from storage, not live">
        Snapshot · {m?.context}/{m?.namespace} · observed {observed} UTC · {m?.runs.length ?? 0} run(s)
        {lastRun && lastRun.status !== "complete" ? ` · ${lastRun.status}` : ""}
      </span>
      <select value={m?.projectId ?? ""} onChange={(e) => void move(e.target.value)} aria-label="Project">
        <option value="">No project</option>
        {meta.projects.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </select>
      <button onClick={() => void pin()}>Pin</button>
      <button onClick={() => void rerun()} title={`Re-run in ${getScope().context}/${getScope().namespace}`}>
        Run again
      </button>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <MetaProvider>
    <AgentInterface
      llm={llm}
      storage={storage}
      componentLibrary={openuiChatLibrary}
      agentName="KubeScryer spike 3"
      theme={{ mode: "light" }}
      starters={[{ displayText: "Cluster health", prompt: "Give me a cluster health overview." }]}
    >
      <AgentInterface.Sidebar>
        <Sidebar />
      </AgentInterface.Sidebar>
      <AgentInterface.ThreadHeader start={<ScopeControl />} end={<ThreadActions />} showChatTitle={false} />
    </AgentInterface>
  </MetaProvider>,
);

import { useThreadList } from "@openuidev/react-headless";
import { AgentInterface, SidebarItem } from "@openuidev/react-ui";
import { useEffect, useState, type ReactNode } from "react";
import { MetaRefresher, useAskInNewThread, useMeta } from "./meta";
import { setScope } from "./scope";

type RemovableProps = { label: string; onRemove: () => void; children: ReactNode };

function Removable({ label, onRemove, children }: RemovableProps) {
  return (
    <div className="ks-row">
      {children}
      <button className="ks-remove" aria-label={label} title={label} onClick={onRemove}>
        ×
      </button>
    </div>
  );
}

function NewProject({ onDone }: { onDone: () => void }) {
  const { act } = useMeta();
  const [name, setName] = useState("");
  return (
    <form
      className="ks-new-project"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim()) void act("POST", "/api/projects", { name: name.trim() });
        onDone();
      }}
    >
      <input
        autoFocus
        value={name}
        maxLength={100}
        placeholder="Project name"
        aria-label="Project name"
        onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => e.key === "Escape" && onDone()}
        onBlur={() => !name.trim() && onDone()}
      />
    </form>
  );
}

export function Sidebar() {
  const { meta, act } = useMeta();
  const threads = useThreadList((s) => s.threads);
  const selected = useThreadList((s) => s.selectedThreadId);
  const selectThread = useThreadList((s) => s.selectThread);
  const loadThreads = useThreadList((s) => s.loadThreads);
  const ask = useAskInNewThread();
  const [adding, setAdding] = useState(false);

  // The stock sidebar loads the thread list on mount; a replacement has to do it too.
  useEffect(() => loadThreads(), [loadThreads]);

  const infoOf = (id: string) => meta?.threads[id]?.thread;
  const open = (id: string) => {
    const bound = infoOf(id);
    // Opening a conversation moves the scope control to that conversation's scope.
    if (bound) setScope({ context: bound.context, namespace: bound.namespace });
    selectThread(id);
  };
  const row = (t: { id: string; title: string }) => {
    const info = infoOf(t.id);
    return (
      <SidebarItem
        key={t.id}
        selected={t.id === selected}
        onClick={() => open(t.id)}
        title={info ? `${t.title}\n${info.context} / ${info.namespace}` : t.title}
        trailing={info && <span className="ks-scope-tag">{info.namespace}</span>}
      >
        {info?.rerun_of ? "↻ " : ""}
        {t.title}
      </SidebarItem>
    );
  };
  const projects = meta?.projects ?? [];
  const pins = meta?.pins ?? [];

  return (
    <>
      <MetaRefresher />
      <AgentInterface.SidebarHeader />
      <AgentInterface.NewChatButton />
      <AgentInterface.SidebarContent>
        {pins.length > 0 && <div className="ks-heading">Pinned</div>}
        {pins.map((p) => (
          <Removable
            key={p.id}
            label={`Unpin ${p.title}`}
            onRemove={() => void act("DELETE", `/api/pins/${p.id}`)}
          >
            <SidebarItem
              title={`Run against the selected scope:\n${p.prompt}`}
              onClick={() => void ask(p.prompt)}
              trailing={<span className="ks-run">Run ▸</span>}
            >
              {p.title}
            </SidebarItem>
          </Removable>
        ))}
        <div className="ks-heading">
          Projects
          <button className="ks-link" onClick={() => setAdding(true)}>
            + new
          </button>
        </div>
        {adding && <NewProject onDone={() => setAdding(false)} />}
        {projects.map((p) => (
          <Removable
            key={p.id}
            label={`Delete project ${p.name} (keeps its conversations)`}
            onRemove={() => void act("DELETE", `/api/projects/${p.id}`)}
          >
            <details className="ks-project" open>
              <summary>{p.name}</summary>
              {threads.filter((t) => infoOf(t.id)?.project_id === p.id).map(row)}
            </details>
          </Removable>
        ))}
        <div className="ks-heading">Recent</div>
        {threads.filter((t) => !infoOf(t.id)?.project_id).map(row)}
      </AgentInterface.SidebarContent>
    </>
  );
}

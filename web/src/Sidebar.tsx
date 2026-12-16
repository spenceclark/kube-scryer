import { useThreadList } from "@openuidev/react-headless";
import { AgentInterface, SidebarItem, useNav } from "@openuidev/react-ui";
import { useEffect, useState, type ReactNode } from "react";
import { age } from "./age";
import type { Meta } from "./api";
import { ChatMenu } from "./ChatMenu";
import { MetaRefresher, useAskInNewThread, useMeta } from "./meta";
import { ALL, setScope } from "./scope";
import { SettingsLink } from "./Settings";

/** The current time, refreshed often enough for ages shown in minutes. */
function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

/** When a chat was last asked something, in milliseconds. */
function lastAsked({ thread, runs }: Meta["threads"][string]): number {
  const run = runs.at(-1);
  return run ? run.started_at * 1000 : thread.created_at;
}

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
        className="ks-field"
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
  const { path, navigate } = useNav();
  const [adding, setAdding] = useState(false);
  const now = useNow();

  // The stock sidebar loads the thread list on mount; a replacement has to do it too.
  useEffect(() => loadThreads(), [loadThreads]);

  const infoOf = (id: string) => meta?.threads[id]?.thread;
  const open = (id: string) => {
    const bound = infoOf(id);
    // Opening a conversation moves the scope control to that conversation's scope.
    if (bound) setScope({ context: bound.context, namespace: bound.namespace });
    selectThread(id);
    navigate(undefined); // leaves the Settings page
  };
  const row = (t: { id: string; title: string }) => {
    const entry = meta?.threads[t.id];
    const info = entry?.thread;
    const title = info?.title ?? t.title;
    const asked = entry && lastAsked(entry);
    return (
      <div key={t.id} className="ks-row ks-chat">
        <SidebarItem
          selected={t.id === selected && path === undefined}
          onClick={() => open(t.id)}
          title={
            info && asked
              ? `${title}\n${info.context} / ${info.namespace}\n${new Date(asked).toLocaleString()}`
              : title
          }
        >
          <span className="ks-chat-title">{title}</span>
          {info && asked && (
            <span className="ks-chat-meta">
              <span className="ks-age">
                {age(asked, now)}
                {info.rerun_of && (
                  <span
                    className="ks-rerun"
                    role="img"
                    aria-label="Re-run"
                    title="Made with Run again from an earlier chat"
                  >
                    ↻
                  </span>
                )}
              </span>
              <span className="ks-tag ks-cluster-tag">{info.context}</span>
              <span className="ks-tag">{info.namespace === ALL ? "All ns" : info.namespace}</span>
            </span>
          )}
        </SidebarItem>
        <ChatMenu id={t.id} title={title} />
      </div>
    );
  };
  // Newest activity first, so the list is in the order of the ages it shows.
  const order = (id: string) => {
    const entry = meta?.threads[id];
    return entry ? lastAsked(entry) : Number.MAX_VALUE; // just created: not in the metadata yet
  };
  const recent = [...threads].sort((a, b) => order(b.id) - order(a.id));
  const projects = meta?.projects ?? [];
  const pins = meta?.pins ?? [];

  return (
    <>
      <MetaRefresher />
      <AgentInterface.SidebarHeader />
      <AgentInterface.NewChatButton />
      <AgentInterface.SidebarContent>
        <div className="ks-list">
          {pins.length > 0 && <div className="ks-heading">Pinned</div>}
          {pins.map((p) => (
            <Removable
              key={p.id}
              label={`Unpin ${p.title}`}
              onRemove={() => void act("DELETE", `/api/pins/${p.id}`)}
            >
              <SidebarItem
                title={`Ask this in a new chat, for the cluster and namespace selected at the top:\n${p.prompt}`}
                onClick={() => void ask(p.prompt)}
              >
                <span className="ks-chat-title">{p.title}</span>
                <span className="ks-chat-meta">
                  <span className="ks-run">▸ Run in a new chat</span>
                </span>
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
                {recent.filter((t) => infoOf(t.id)?.project_id === p.id).map(row)}
              </details>
            </Removable>
          ))}
          <div className="ks-heading">Recent</div>
          {recent.filter((t) => !infoOf(t.id)?.project_id).map(row)}
        </div>
      </AgentInterface.SidebarContent>
      <AgentInterface.SidebarFooter>
        <SettingsLink />
      </AgentInterface.SidebarFooter>
    </>
  );
}

import { useThread, useThreadList } from "@openuidev/react-headless";
import { useNav } from "@openuidev/react-ui";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { request, type Meta } from "./api";
import { ALL, getScope, markNextThreadAsRerunOf, setScope } from "./scope";

/** App-owned metadata the SDK's Thread type has no room for: scope, projects, pins and runs. */
type Call = [method: string, url: string, body?: unknown];
type MetaValue = {
  meta: Meta | null;
  reload: () => Promise<void>;
  /** Call the server, then reload. Failures are shown to the user; false says there was one. */
  act: (...call: Call) => Promise<boolean>;
};

const MetaContext = createContext<MetaValue | null>(null);

export function useMeta(): MetaValue {
  const value = useContext(MetaContext);
  if (!value) throw new Error("useMeta needs a MetaProvider");
  return value;
}

export function MetaProvider({ children }: { children: ReactNode }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [problem, setProblem] = useState("");
  const reload = useCallback(async () => {
    try {
      const next = await request<Meta>("GET", "/api/meta");
      setMeta(next);
      setProblem("");
      const first = next.contexts[0];
      if (first && !next.contexts.includes(getScope().context))
        setScope({ context: first, namespace: ALL });
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "The server is not answering");
    }
  }, []);
  const act = useCallback(
    async (...call: Call) => {
      try {
        await request(...call);
        await reload();
        return true;
      } catch (e) {
        setProblem(e instanceof Error ? e.message : "That did not work");
        return false;
      }
    },
    [reload],
  );
  useEffect(() => void reload(), [reload]);
  return (
    <MetaContext.Provider value={{ meta, reload, act }}>
      {problem && (
        <div className="ks-problem" role="alert">
          {problem}
          <button className="ks-link" onClick={() => setProblem("")}>
            dismiss
          </button>
        </div>
      )}
      {children}
    </MetaContext.Provider>
  );
}

/**
 * Reload metadata whenever a run starts or ends, or the thread list changes: a new chat must show
 * its project and scope while it is still answering. Must sit inside the chat.
 */
export function MetaRefresher() {
  const { reload } = useMeta();
  const isRunning = useThread((s) => s.isRunning);
  const threadCount = useThreadList((s) => s.threads.length);
  useEffect(() => {
    void reload();
  }, [isRunning, threadCount, reload]);
  return null;
}

/** Ask a question in a fresh conversation under the currently selected scope. */
export function useAskInNewThread() {
  const switchToNewThread = useThreadList((s) => s.switchToNewThread);
  const processMessage = useThread((s) => s.processMessage);
  const { navigate } = useNav();
  return async (prompt: string, rerunOf?: string) => {
    switchToNewThread();
    navigate(undefined); // leaves the Settings page
    markNextThreadAsRerunOf(rerunOf ?? null);
    try {
      await processMessage({ role: "user", content: prompt });
    } finally {
      markNextThreadAsRerunOf(null);
    }
  };
}

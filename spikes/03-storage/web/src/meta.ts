import { useCallback, useEffect, useState } from "react";

export type Run = { id: string; status: string; started_at: number; observed_at: number | null };
export type ThreadMeta = {
  projectId: string | null;
  context: string;
  namespace: string;
  rerunOf: string | null;
  runs: Run[];
};
export type Project = { id: string; name: string };
export type Pin = { id: string; title: string; prompt: string; project_id: string | null };
export type Meta = {
  contexts: Record<string, string[]>;
  projects: Project[];
  pins: Pin[];
  threads: Record<string, ThreadMeta>;
};

const EMPTY: Meta = { contexts: {}, projects: [], pins: [], threads: {} };

/** App-owned metadata the SDK's Thread type has no room for (scope, project, pins, runs). */
export function useMeta(refreshKey: unknown) {
  const [meta, setMeta] = useState<Meta>(EMPTY);
  const reload = useCallback(async () => {
    setMeta(await (await fetch("/api/meta")).json());
  }, []);
  useEffect(() => {
    void reload();
  }, [reload, refreshKey]);
  return { meta, reload };
}

export const post = (url: string, body: unknown) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

import { useSyncExternalStore } from "react";

/** The cluster scope selected in the app chrome. The model never sets this. */
export type Scope = { context: string; namespace: string };

let current: Scope = { context: "kind-kubescryer", namespace: "All" };
const listeners = new Set<() => void>();

export const getScope = () => current;
export const setScope = (next: Scope) => {
  current = next;
  listeners.forEach((l) => l());
};
export const useScope = () =>
  useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
  );

/** fetch that stamps every SDK request (runs and thread creation) with the selected scope. */
export const scopedFetch: typeof fetch = (input, init) => {
  const headers = new Headers(init?.headers);
  headers.set("X-KS-Context", current.context);
  headers.set("X-KS-Namespace", current.namespace);
  return fetch(input, { ...init, headers });
};

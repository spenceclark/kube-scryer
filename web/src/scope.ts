import { useSyncExternalStore } from "react";
import { problem } from "./api";
import { ensureAcknowledged } from "./consent";

/** The cluster scope selected in the app chrome. The model never sets this. */
export type Scope = { context: string; namespace: string };
export const ALL = "All";

const KEY = "kubescryer.scope";
let current: Scope = load();
let rerunOf: string | null = null;
const listeners = new Set<() => void>();

function load(): Scope {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (saved && typeof saved === "object" && "context" in saved && "namespace" in saved)
      return { context: String(saved.context), namespace: String(saved.namespace) };
  } catch {
    // A broken saved value is the same as none.
  }
  return { context: "", namespace: ALL };
}

export const getScope = () => current;
export function setScope(next: Scope) {
  current = next;
  localStorage.setItem(KEY, JSON.stringify(next));
  listeners.forEach((l) => l());
}
export const useScope = () =>
  useSyncExternalStore((l) => {
    listeners.add(l);
    return () => listeners.delete(l);
  }, getScope);

/** Link the next created conversation to the one it re-runs. */
export const markNextThreadAsRerunOf = (id: string | null) => {
  rerunOf = id;
};

/** Keep a copy of what the next question sends to the model. Only ever for one question. */
let capture = false;
const captureListeners = new Set<() => void>();
export const captureNext = (on: boolean) => {
  capture = on;
  captureListeners.forEach((l) => l());
};
export const useCaptureNext = () =>
  useSyncExternalStore((l) => {
    captureListeners.add(l);
    return () => captureListeners.delete(l);
  }, () => capture);

let asked = 0;
/** When the last question went to the server, on the clock of performance.now(). */
export const askedAt = () => asked;

/**
 * fetch for every SDK request. Stamps the selected scope, asks before a cluster's data first goes
 * to the model, and turns refusals into the server's own words.
 */
export const scopedFetch: typeof fetch = async (input, init) => {
  const url = String(input instanceof Request ? input.url : input);
  const asking = url.endsWith("/create") || url.endsWith("/api/chat");
  if (asking) await ensureAcknowledged(current.context);
  const headers = new Headers(init?.headers);
  if (current.context) headers.set("X-KS-Context", current.context);
  headers.set("X-KS-Namespace", current.namespace);
  if (url.endsWith("/create") && rerunOf) headers.set("X-KS-Rerun-Of", rerunOf);
  if (url.endsWith("/api/chat")) {
    asked = performance.now();
    if (capture) headers.set("X-KS-Capture", "1");
    captureNext(false);
  }
  const response = await fetch(input, { ...init, headers });
  if (asking && !response.ok) throw new Error(await problem(response));
  return response;
};

import { useEffect, useRef, useSyncExternalStore } from "react";
import { request, type Meta } from "./api";

/**
 * Cluster data goes to a model, so the first question to each cluster asks first.
 * The server enforces the same rule; this is the dialog for it.
 */
type Pending = { context: string; model: string; settle: (allowed: boolean) => void };
let pending: Pending | null = null;
const listeners = new Set<() => void>();
const set = (next: Pending | null) => {
  pending = next;
  listeners.forEach((l) => l());
};

export async function ensureAcknowledged(context: string): Promise<void> {
  if (!context) throw new Error("Choose a cluster first");
  const meta = await request<Meta>("GET", "/api/meta");
  if (meta.acknowledged.includes(context)) return;
  const allowed = await new Promise<boolean>((settle) =>
    set({ context, model: meta.model, settle }),
  );
  set(null);
  if (!allowed) throw new Error("Not sent: you chose not to share this cluster's data");
  await request("POST", `/api/clusters/${encodeURIComponent(context)}/acknowledge`, {
    model: meta.model,
  });
}

export function ConsentDialog() {
  const ask = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => pending,
  );
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (ask) dialog.current?.showModal();
    else dialog.current?.close();
  }, [ask]);
  return (
    <dialog ref={dialog} className="ks-dialog" onCancel={() => ask?.settle(false)}>
      <h2>Send data from “{ask?.context}” to the model?</h2>
      <p>
        To answer, KubeScryer sends what it reads from this cluster to <code>{ask?.model}</code>:
        resource names, labels, images, statuses, events, ConfigMaps and excerpts of pod logs. The
        cluster’s own permissions decide what it can read. Secret values are never sent, only
        Secret names, types and keys.
      </p>
      <p>
        Logs and ConfigMaps can contain anything. Values that look like credentials are hidden, but
        some can be missed. You can turn off ConfigMaps, Secret names and pod logs in Settings.
      </p>
      <div className="ks-dialog-actions">
        <button className="ks-button" onClick={() => ask?.settle(false)}>
          Don’t send
        </button>
        <button className="ks-button ks-primary" onClick={() => ask?.settle(true)}>
          Allow for this cluster
        </button>
      </div>
    </dialog>
  );
}

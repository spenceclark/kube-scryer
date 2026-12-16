import { SidebarItem, useNav } from "@openuidev/react-ui";
import { useId, useState, type ReactNode } from "react";
import type { Settings as Values } from "./api";
import { useMeta } from "./meta";

export const SETTINGS = "settings";

function Gear() {
  return (
    <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="12" cy="12" r="3" />
      <circle cx="12" cy="12" r="7" />
      <path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.2 2.2M16.9 16.9l2.2 2.2M4.9 19.1l2.2-2.2M16.9 7.1l2.2-2.2" />
    </svg>
  );
}

export function SettingsLink() {
  return (
    <SidebarItem className="ks-settings-link" path={SETTINGS} icon={<Gear />}>
      Settings
    </SidebarItem>
  );
}

type SwitchProps = { name: keyof Values; title: string; children: ReactNode };

function Switch({ name, title, children }: SwitchProps) {
  const { meta, act } = useMeta();
  const [saving, setSaving] = useState(false);
  const id = useId();
  const change = async (on: boolean) => {
    setSaving(true);
    await act("PUT", `/api/settings/${name}`, { on });
    setSaving(false);
  };
  return (
    <div className="ks-setting">
      <div>
        <label htmlFor={id}>{title}</label>
        <p id={`${id}-about`}>{children}</p>
      </div>
      <input
        id={id}
        type="checkbox"
        role="switch"
        className="ks-switch"
        aria-describedby={`${id}-about`}
        checked={meta?.settings?.[name] ?? false}
        disabled={saving}
        onChange={(e) => void change(e.target.checked)}
      />
    </div>
  );
}

export function SettingsPage() {
  const { meta } = useMeta();
  const { navigate } = useNav();
  return (
    <div className="ks-settings">
      <div className="ks-settings-title">
        <h1>Settings</h1>
        <button className="ks-button" onClick={() => navigate(undefined)}>
          Back to chat
        </button>
      </div>
      {meta && !meta.settings && <p>Restart KubeScryer to use this page.</p>}
      {meta?.settings && (
        <>
          <h2>Privacy</h2>
          <p>
            What KubeScryer may read from your clusters and send to <code>{meta.model}</code>. Secret
            values are never sent, whatever you choose here.
          </p>
          <div className="ks-settings-group">
            <Switch name="configmaps" title="ConfigMaps">
              Their names, keys and values.
            </Switch>
            <Switch name="secret_names" title="Secret names">
              Names, types and keys of Secrets.
            </Switch>
            <Switch name="pod_logs" title="Pod logs">
              Log lines, and the last output of a container that stopped.
            </Switch>
          </div>
          <p>
            What is off is not read, and references to it in other objects and messages are hidden.
            In free text, such as event messages and command arguments, a name can still be missed. A
            change applies from the next question. Chats that may already hold something you turn off stay readable, but
            follow-up questions need a new chat.
          </p>
          <h2>Experimental</h2>
          <div className="ks-settings-group">
            <Switch name="field_selection" title="Schema-aware field selection">
              The model names the fields it needs, and only those are sent. In our tests this used
              about 25% fewer tokens, but got fewer answers right (29 of 39, against 34 of 39).
              Applies to new chats.
            </Switch>
          </div>
        </>
      )}
    </div>
  );
}

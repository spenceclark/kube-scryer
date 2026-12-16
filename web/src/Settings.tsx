import { SidebarItem, useNav } from "@openuidev/react-ui";
import { useId, useState, type FormEvent, type ReactNode } from "react";
import type { Inference, Settings as Values } from "./api";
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

type FieldProps = {
  label: string;
  value: string;
  placeholder?: string;
  children?: ReactNode;
  onChange: (value: string) => void;
};

function Field({ label, value, placeholder, children, onChange }: FieldProps) {
  const id = useId();
  return (
    <div className="ks-form-field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        value={value}
        placeholder={placeholder}
        aria-describedby={`${id}-about`}
        autoComplete="off"
        spellCheck={false}
        onChange={(e) => onChange(e.target.value)}
      />
      <p id={`${id}-about`}>{children}</p>
    </div>
  );
}

const MODEL_EXAMPLES: Record<string, string> = {
  anthropic: "claude-sonnet-5",
  openrouter: "vendor/model",
  ollama: "name:tag, as in ollama list",
};

function ModelForm() {
  const { meta, act } = useMeta();
  const [draft, setDraft] = useState<Inference | null>(null);
  const [saving, setSaving] = useState(false);
  const id = useId();
  const saved = meta?.inference;
  const presets = meta?.presets ?? [];
  if (!saved) return <p>Restart KubeScryer to choose the model here.</p>;
  const { provider, endpoint, token_env, model } = draft ?? saved;
  const values = { provider, endpoint, token_env, model };
  const edit = (change: Partial<Inference>) => setDraft({ ...values, ...change });
  const choose = (name: string) => {
    const preset = presets.find((p) => p.provider === name);
    if (!preset) return;
    // Another provider does not have this model, so its name has to be given again.
    edit({ provider: name, endpoint: preset.endpoint, token_env: preset.token_env, model: "" });
  };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    if (await act("PUT", "/api/inference", values)) setDraft(null);
    setSaving(false);
  };
  return (
    <form className="ks-settings-group ks-model" onSubmit={(e) => void save(e)}>
      <div className="ks-form-field">
        <label htmlFor={id}>Provider</label>
        <select id={id} value={provider} onChange={(e) => choose(e.target.value)}>
          {presets.map((p) => (
            <option key={p.provider} value={p.provider}>
              {p.label}
            </option>
          ))}
        </select>
      </div>
      <Field label="Endpoint" value={endpoint} onChange={(v) => edit({ endpoint: v })}>
        {provider === "openai" &&
          "Any OpenAI-compatible server works here, such as LM Studio or vLLM."}
      </Field>
      <Field label="Token variable" value={token_env} onChange={(v) => edit({ token_env: v })}>
        The name of the environment variable that holds the token, not the token itself.
        {provider === "ollama" && " Leave it empty for a local Ollama."}
        {token_env && token_env === saved.token_env && (
          <strong>{saved.token_found ? " It is set." : " It is not set on this computer."}</strong>
        )}
      </Field>
      <Field
        label="Model"
        value={model}
        placeholder={MODEL_EXAMPLES[provider] ?? "The provider's name for it"}
        onChange={(v) => edit({ model: v })}
      >
        {provider === "ollama" &&
          "It must support tools. Ollama may allow only 4k tokens of context by default, and a typical question needs about 20k: set OLLAMA_CONTEXT_LENGTH to 32768 or more before starting Ollama."}
      </Field>
      <div className="ks-model-actions">
        {draft && (
          <button type="button" className="ks-button" onClick={() => setDraft(null)}>
            Cancel
          </button>
        )}
        <button className="ks-button ks-primary" disabled={!draft || !model.trim() || saving}>
          {draft ? "Save" : "Saved"}
        </button>
      </div>
    </form>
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
          <h2>Model</h2>
          <ModelForm />
          <p>
            A change applies from the next question, in open chats too. KubeScryer asks again before
            it sends a cluster’s data to a model or endpoint you have not allowed.
          </p>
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
            <Switch name="inspector" title="Inspector">
              A panel beside each chat that shows what was sent to the model: the steps, the sizes,
              the tokens and, only for a question where you ask for it, the exact content. It is
              kept in memory until KubeScryer stops.
            </Switch>
          </div>
        </>
      )}
    </div>
  );
}

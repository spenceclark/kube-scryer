export type Usage = {
  requests: number;
  input_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  output_tokens: number;
  cost_usd?: number | null; // null when the price is not known
};
export type Run = {
  id: string;
  question_id?: string | null; // the user message it answers
  status: "running" | "complete" | "partial" | "error";
  started_at: number;
  finished_at: number | null;
  model: string;
  usage: Usage | null;
  warnings: string[];
};
export type Thread = {
  id: string;
  title: string;
  created_at: number; // milliseconds, unlike the runs
  project_id: string | null;
  context: string;
  namespace: string;
  rerun_of: string | null;
};
export type Project = { id: string; name: string };
export type Pin = { id: string; title: string; prompt: string; project_id: string | null };
export type Settings = {
  configmaps: boolean;
  secret_names: boolean;
  pod_logs: boolean;
  field_selection: boolean;
  inspector: boolean;
};
export type Inference = {
  provider: string;
  endpoint: string;
  token_env: string; // the variable's name; the token itself never gets here
  model: string;
};
export type Preset = { provider: string; label: string; endpoint: string; token_env: string };
export type Meta = {
  model: string; // names the endpoint too when it is not the provider's own
  inference?: Inference & { token_found: boolean }; // like settings, absent on an older server
  presets?: Preset[];
  contexts: string[];
  acknowledged: string[];
  settings?: Settings; // absent while an older server is still running
  projects: Project[];
  pins: Pin[];
  threads: Record<string, { thread: Thread; runs: Run[] }>;
};
export type ClusterInfo = {
  cluster_wide: boolean;
  excess: string[];
  namespaces: { name: string; readable: boolean }[];
};

export async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const response = await fetch(url, {
    method,
    ...(body === undefined
      ? {}
      : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!response.ok) throw new Error(await problem(response));
  return (response.status === 204 ? undefined : await response.json()) as T;
}

/** The server's own explanation of a refusal, which is always safe to show. */
export async function problem(response: Response): Promise<string> {
  try {
    const { detail } = (await response.clone().json()) as { detail?: unknown };
    if (typeof detail === "string") return detail;
  } catch {
    // Not JSON: fall through to the status.
  }
  return `Request failed (${response.status})`;
}

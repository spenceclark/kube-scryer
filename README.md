<p align="center">
  <img src="assets/logo.png" alt="KubeScryer logo" width="320">
</p>

# KubeScryer

A local, read-only Kubernetes explorer: ask a natural-language question about a cluster and get an interactive visualisation of its current state.

- Design and spike plan: [kubescryer-design-and-spikes.md](kubescryer-design-and-spikes.md)
- Spikes: [spikes/](spikes/), one folder per spike, each with its own README and verdict.
- Spike decision summary: [spikes/DECISION.md](spikes/DECISION.md)
- Style guide and design tokens: [docs/style-guide.md](docs/style-guide.md)

## Run it

You need [uv](https://docs.astral.sh/uv/), Node 24 or newer, `kubectl`, and an `ANTHROPIC_API_KEY` in your environment. To use another provider or a local model instead, choose it in Settings once KubeScryer is running.

1. **Build the web app and install the server.**

   ```powershell
   cd web; npm ci; npm run build
   cd ../server; uv sync
   ```

2. **Install the Kubernetes MCP server**, v0.2.0, from its [release page](https://github.com/containers/kubernetes-mcp-server/releases/tag/v0.2.0). Check the file against the sha256 shown there, then save it as `~/.kubescryer/bin/kubernetes-mcp-server.exe` (no `.exe` outside Windows), or point `KS_MCP_BIN` at it.

3. **Create a read-only identity** in the cluster. This uses your own access once, through `kubectl`. Add `--dry-run` to see the manifests first, or `--namespace NAME` (repeatable) to limit it to some namespaces.

   ```powershell
   uv run kubescryer identity create --kubeconfig PATH --context NAME
   uv run kubescryer clusters add NAME-kubescryer.kubeconfig
   ```

   For usage over time, add `--prometheus NAMESPACE/SERVICE:PORT` to `identity create`. It names a Prometheus inside the cluster that also collects from kube-state-metrics, such as `monitoring/prometheus-operated:9090`.

   That file holds a token, so delete it once the cluster is added. To revoke access, delete the `kubescryer` namespace.

4. **Start it.** It listens on 127.0.0.1 only.

   ```powershell
   uv run kubescryer serve
   ```

| Variable | Default | Meaning |
|---|---|---|
| `KS_MODEL` | `anthropic:claude-sonnet-5` | `PROVIDER:MODEL`, used until you save a model in Settings. Claude 5.5 models work, but hold back text after a tool call. |
| `KS_HOME` | `~/.kubescryer` | Database and registered clusters |
| `KS_PORT` | `8765` | Port |
| `KS_MCP_BIN` | `~/.kubescryer/bin/...` | Kubernetes MCP server |
| `KS_OTLP_ENDPOINT` | none | Where to send traces while the inspector is on, such as `http://127.0.0.1:4318/v1/traces`. They hold sizes, times and tokens, no content. |

**Settings**, at the bottom of the sidebar, has the rest. They are kept in the database and apply from the next question:

- **Model:** the provider (Anthropic, OpenAI, Google, OpenRouter or Ollama), its endpoint, the name of the environment variable that holds the token, and the model. Only the variable's name is stored, never the token. For another OpenAI-compatible server, choose OpenAI and change the endpoint.
- **Privacy:** turn off sharing ConfigMaps, Secret names or pod logs with the model. All three are on by default.
- **Experimental:** schema-aware field selection, where the model names the fields it needs and only those are sent. Off by default; applies to new chats. See [the spike](spikes/06-field-selection/README.md).
- **Experimental:** the inspector, a panel that shows what was sent to the model for each answer: steps, sizes and tokens, and the exact content for a question where you ask for it. Kept in memory only. Off by default. See [the spike](spikes/07-inference-inspector/README.md).

## What it can and cannot see

- **Only the clusters you add.** `~/.kube/config` is never read.
- **RBAC decides what it can read**, ConfigMaps and Secrets included. KubeScryer has no tool that changes anything. If the identity could do more than read, the header says so.
- **Secret values are the one exception.** KubeScryer shows a Secret's name, type and keys, and drops the values before anything reaches the model or the disk. `identity create` leaves Secrets out unless you add `--include-secrets`.
- **You can share less.** What is off in Settings is not read. References to it in other objects and messages are replaced by `[not shared]`: fields such as `secretName` reliably, free text such as event messages and command arguments on a best-effort basis. A chat that may already hold something you turn off can still be read, but not continued, because every follow-up sends the whole chat again.
- **Gaps are shown.** Access is checked before every list. Where the identity has no cluster-wide access, each namespace is read separately, and the ones it cannot read are named in the answer and under "Incomplete" in the header.
- **History needs Prometheus.** Everything else is the current state. KubeScryer queries it through the API server and only asks about namespaces the identity can read. Prometheus itself has no such limit, so the token could be used to read every namespace's metrics.
- **Data goes to the model provider.** Names, statuses, events, object specs, ConfigMaps and log lines that a question needs are sent to the configured model. You confirm this once per cluster, model and endpoint. Values that look like credentials are redacted on a best-effort basis, which is not a guarantee.
- **History is stored unencrypted** in `~/.kubescryer/kubescryer.db`. Cluster tokens are stored next to it.

## Develop

```powershell
cd server; uv run ruff format; uv run ruff check; uv run pyright; uv run pytest
cd web; npm test; npm run build
```

The model's component prompt is generated from `web/src/library.ts`. After changing a component, run `npm run prompt` and commit `openui_prompt.txt`; the build fails when it is stale.

`dev/kind-up.sh` starts a free local cluster with healthy and deliberately broken workloads, and writes read-only kubeconfigs to `dev/.local/`. `dev/kind-down.sh` removes it.

<p align="center">
  <img src="assets/logo.png" alt="KubeScryer logo" width="320">
</p>

# KubeScryer

Ask a question about your Kubernetes cluster in plain language, and get an interactive visual answer: pod grids, resource charts, tables and info panels, drawn while the data comes in.

KubeScryer runs on your own computer and is read-only. A language model of your choice decides what to look up and how to show it. Your cluster's RBAC decides what it can see, and Secret values are always hidden.

<p align="center">
  <img src="assets/screenshot.png" alt="KubeScryer answering the question: What is wrong with checkout? An info panel shows restarts, CPU and memory, the Ingress and Service in front of the Deployment, and one failing pod of eight." width="820">
</p>
<p align="center"><em>The app with sample data and a scripted answer.</em></p>

Questions you can ask:

- Which deployments are short of replicas, and why?
- What is wrong with `checkout`?
- Which pods are close to their memory limit?
- Does every Ingress route to a Service that exists?
- How did memory use in `shop` change over the last day? (needs Prometheus)

KubeScryer is at an early stage (version 0.1.0) and is installed from source.

## Features

- **Answers you can look at.** The model builds each answer from a fixed set of components with [OpenUI](https://www.openui.com/), and follow-up questions continue the same chat.
- **Info panel.** A question about one pod, workload or node gets a panel with its status, usage, related objects, conditions and labels.
- **Your choice of model.** Anthropic, OpenAI, Google, OpenRouter, a local model through Ollama, or any OpenAI-compatible server.
- **Privacy switches.** Keep ConfigMaps, Secret names or pod logs away from the model.
- **Usage over time.** CPU, memory, restarts and available replicas from a Prometheus in the cluster.
- **Honest about gaps.** What the identity may not read is named in the answer, not silently left out.
- **History.** Chats are kept on your computer, and can be pinned, grouped in projects and run again. Each answer shows its time, tokens and cost.
- **Experimental:** schema-aware field selection and an inference inspector, both off by default. See [Settings](#settings).

## Requirements

- [uv](https://docs.astral.sh/uv/), which also installs Python 3.14 if you don't have it
- Node.js 24 or newer
- `kubectl`, and enough access to the cluster to create a ServiceAccount and its roles
- An API key for a model provider, or a local [Ollama](https://ollama.com/)
- Optional: metrics-server in the cluster for current CPU and memory use, and Prometheus for history

KubeScryer is developed on Windows. It should also run on macOS and Linux, but has not been tested there yet.

## Quick start

1. **Get the code, build the web app and install the server.**

   ```shell
   git clone https://github.com/spenceclark/kube-scryer.git
   cd kube-scryer/web
   npm ci
   npm run build
   cd ../server
   uv sync
   ```

   Run the `uv` commands below in `server/`.

2. **Install the [Kubernetes MCP server](https://github.com/containers/kubernetes-mcp-server)**, which KubeScryer uses to read the cluster. Download v0.2.0 for your system from its [release page](https://github.com/containers/kubernetes-mcp-server/releases/tag/v0.2.0), such as `kubernetes-mcp-server-windows-amd64.exe` or `kubernetes-mcp-server-darwin-arm64`, and check it against the sha256 shown there. Save it as `~/.kubescryer/bin/kubernetes-mcp-server` (with `.exe` on Windows), or point `KS_MCP_BIN` at it. On macOS and Linux, make it executable with `chmod +x`.

3. **Create a read-only identity** in the cluster. This uses your own access once, through `kubectl`. Add `--dry-run` to see the manifests first, or `--namespace NAME` (repeatable) to limit it to some namespaces.

   ```shell
   uv run kubescryer identity create --kubeconfig PATH --context NAME
   uv run kubescryer clusters add NAME-kubescryer.kubeconfig
   ```

   For usage over time, add `--prometheus NAMESPACE/SERVICE:PORT` to `identity create`. It names a Prometheus inside the cluster that also collects from kube-state-metrics, such as `monitoring/prometheus-operated:9090`.

   The first command prints the name of the file it writes. That file holds a token, so delete it once the cluster is added. To revoke access, delete the `kubescryer` namespace.

4. **Start it.** It opens in your browser and listens on 127.0.0.1 only.

   ```shell
   uv run kubescryer serve
   ```

   The default model is Claude Sonnet 5, with the key in `ANTHROPIC_API_KEY`. To use another provider or a local model, choose it in Settings.

You can also add a kubeconfig of your own, as long as it signs in with a token or an embedded client certificate. Sign-in plugins, which many managed clusters use, are not supported: use `identity create` for those.

## Configuration

### Settings

**Settings**, at the bottom of the sidebar, are kept in the local database and apply from the next question unless noted.

- **Model:** the provider, its endpoint, the name of the environment variable that holds the token, and the model. Only the variable's name is stored, never the token. For another OpenAI-compatible server, such as LM Studio or vLLM, choose OpenAI and change the endpoint.
- **Privacy:** turn off sharing ConfigMaps, Secret names or pod logs with the model. All three are on by default.
- **Schema-aware field selection** (experimental): the model names the fields it needs and only those are sent. It used about 25% fewer tokens in our tests, but got fewer answers right. Off by default; applies to new chats. [More about it](spikes/06-field-selection/README.md).
- **Inspector** (experimental): a panel that shows what was sent to the model for each answer: steps, sizes and tokens, and the exact content for a question where you ask for it. Kept in memory only. Off by default. [More about it](spikes/07-inference-inspector/README.md).

### Choosing a model

The [model benchmark](docs/model-benchmark.md) compares eleven models on the same questions, with their accuracy, speed and cost.

- **Ollama:** the model must support tools. A typical question needs about 20k tokens of context, and Ollama may allow only 4k by default, so set `OLLAMA_CONTEXT_LENGTH` to 32768 or more before starting it.
- **Google:** so far only tested against a stand-in for its API. Reports are welcome.

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `KS_MODEL` | `anthropic:claude-sonnet-5` | `PROVIDER:MODEL`, used until you save a model in Settings. Claude 5.5 models work, but hold back text after a tool call. |
| `KS_HOME` | `~/.kubescryer` | Database and registered clusters |
| `KS_PORT` | `8765` | Port |
| `KS_MCP_BIN` | `~/.kubescryer/bin/kubernetes-mcp-server` (`.exe` on Windows) | Kubernetes MCP server |
| `KS_WEB_DIST` | `web/dist` | The built web app |
| `KS_OTLP_ENDPOINT` | none | Where to send traces while the inspector is on, such as `http://127.0.0.1:4318/v1/traces`. They hold sizes, times and tokens, no content. |

## Security and privacy

- **Only the clusters you add.** `~/.kube/config` is never read unless you name it yourself.
- **RBAC decides what it can read**, ConfigMaps and Secrets included. KubeScryer has no tool that changes anything. If the identity could do more than read, the header says so.
- **Secret values are the one exception.** KubeScryer shows a Secret's name, type and keys, and drops the values before anything reaches the model or the disk. `identity create` leaves Secrets out unless you add `--include-secrets`.
- **You can share less.** What is off in Settings is not read. References to it in other objects and messages are replaced by `[not shared]`: fields such as `secretName` reliably, free text such as event messages and command arguments on a best-effort basis. A chat that may already hold something you turn off can still be read, but not continued, because every follow-up sends the whole chat again.
- **Gaps are shown.** Access is checked before every list. Where the identity has no cluster-wide access, each namespace is read separately, and the ones it cannot read are named in the answer and under "Incomplete" in the header.
- **History needs Prometheus.** Everything else is the current state. KubeScryer queries it through the API server and only asks about namespaces the identity can read. Prometheus itself has no such limit, so the token could be used to read every namespace's metrics.
- **Data goes to the model provider.** Names, statuses, events, object specs, ConfigMaps and log lines that a question needs are sent to the configured model. You confirm this once per cluster, model and endpoint. Values that look like credentials are redacted on a best-effort basis, which is not a guarantee.
- **History is stored unencrypted** in `~/.kubescryer/kubescryer.db`. Cluster tokens are stored next to it.

Answers come from a language model and can be wrong. Check anything important before you act on it.

## Contributing

Bug reports, ideas and pull requests are welcome. Planned enhancements are [GitHub issues](https://github.com/spenceclark/kube-scryer/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement); for a larger change, please open one first. Leave cluster names, addresses and tokens out of issues and logs.

The server is in `server/` (Python 3.14, FastAPI, Pydantic AI), the web app in `web/` (TypeScript, React, OpenUI). Python code is formatted and linted with Ruff and type-checked with Pyright in strict mode. Before opening a pull request, run these in `server/`:

```shell
uv run ruff format
uv run ruff check
uv run pyright
uv run pytest
```

and these in `web/`:

```shell
npm test
npm run build
```

The model's component prompt is generated from `web/src/library.ts`. After changing a component, run `npm run prompt` and commit `openui_prompt.txt`; the build fails when it is stale. Colours, fonts and logos are in the [style guide](docs/style-guide.md).

### A local test cluster

`dev/kind-up.sh` starts a free local cluster with healthy and deliberately broken workloads, and writes kubeconfigs for it to `dev/.local/`. It needs Bash, Docker, [kind](https://kind.sigs.k8s.io/), `kubectl` and Helm. `PROMETHEUS=0` leaves out Prometheus, and with it the need for Helm. From the repository root:

```shell
KIND=kind bash dev/kind-up.sh
```

It prints the commands that add the cluster to KubeScryer. To remove it:

```shell
KIND=kind bash dev/kind-down.sh
```

[`infra/demo-cluster`](infra/demo-cluster/README.md) builds a larger version on DigitalOcean with Terraform. It costs money while it runs, and you need to replace the Terraform state bucket with your own first.

## Design history

KubeScryer grew out of a [design document](docs/kubescryer-design-and-spikes.md) and a series of technical spikes. The [decision summary](spikes/DECISION.md) explains why it is built the way it is.

## Licence

A licence has not been chosen yet. It will be added before the first release.

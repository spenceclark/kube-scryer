<p align="center">
  <img src="assets/logo.png" alt="KubeScryer logo" width="320">
</p>

# KubeScryer

Ask a question about your Kubernetes cluster in plain language, and get an interactive visual answer: pod grids, resource charts, tables and info panels, drawn while the data comes in.

KubeScryer runs on your own computer and is read-only. A language model of your choice decides what to look up and how to show it. Your cluster's RBAC decides what it can see, and Secret values are always hidden.

<p align="center">
  <a href="https://youtu.be/NVq-_pUykJY"><img src="assets/demo-video.png" alt="Watch the KubeScryer demo video on YouTube. The still shows the info panel of a Deployment with its replicas, CPU, memory and related objects." width="820"></a>
</p>
<p align="center"><em><a href="https://youtu.be/NVq-_pUykJY">Watch the demo</a> (75 seconds, on YouTube).</em></p>

Questions you can ask:

- Which deployments are short of replicas, and why?
- What is wrong with `checkout`?
- Which pods are close to their memory limit?
- Does every Ingress route to a Service that exists?
- How did memory use in `shop` change over the last day? (needs Prometheus)

<p align="center">
  <img src="assets/screenshot.png" alt="KubeScryer answering the question: What is wrong with checkout? An info panel shows restarts, CPU and memory, the Ingress and Service in front of the Deployment, and one failing pod of eight." width="820">
</p>
<p align="center"><em>The app with sample data and a scripted answer.</em></p>

KubeScryer is at an early stage. Install it from [PyPI](https://pypi.org/project/kubescryer/) with `uv tool install kubescryer`, Homebrew or Scoop, and follow the [quick start](#quick-start).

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

To run KubeScryer:

- [uv](https://docs.astral.sh/uv/), which also installs Python 3.14 if you don't have it
- An API key for a model provider, or a local [Ollama](https://ollama.com/)
- A kubeconfig for your cluster. If it signs in with a plugin, such as `aws`, `gke-gcloud-auth-plugin`, `kubelogin` or `doctl`, you need that plugin too, and to be signed in with it
- Optional: metrics-server in the cluster for current CPU and memory use, and Prometheus for history

Optional, to give KubeScryer a read-only identity of its own instead of your access:

- `kubectl`, and access that can create a namespace, a ServiceAccount, a ClusterRole and its bindings (cluster admin, in practice), once per cluster

KubeScryer is developed on Windows. The automated tests also pass on macOS and Linux, but the app has not been tried with a real cluster there yet.

## Quick start

1. **Install KubeScryer.** This includes the web app, so you don't need Node.js.

   ```shell
   uv tool install kubescryer
   ```

   To update later, run `uv tool upgrade kubescryer`. `pipx install kubescryer` works too, if you have Python 3.14.

   Or with Homebrew on macOS and Linux, or Scoop on Windows:

   ```shell
   brew install spenceclark/tap/kubescryer
   ```

   ```powershell
   scoop bucket add spenceclark https://github.com/spenceclark/scoop-bucket
   scoop install kubescryer
   ```

   To run it from source, see [CONTRIBUTING.md](CONTRIBUTING.md#run-it-from-source).

2. **Add your cluster.** Name the kubeconfig and the context. KubeScryer never opens `~/.kube/config` by itself, and keeps a copy of only the context you name.

   ```shell
   kubescryer clusters add ~/.kube/config --context NAME
   ```

   KubeScryer can now read whatever you can. It never changes anything, but for a cluster that matters it is safer to [give it a read-only identity](#a-read-only-identity) instead.

3. **Start it.** It opens in your browser and listens on 127.0.0.1 only.

   ```shell
   kubescryer serve
   ```

   The first start downloads the [Kubernetes MCP server](https://github.com/containers/kubernetes-mcp-server) (about 90 MB), which KubeScryer uses to read the cluster, and checks it. To do that beforehand, run `kubescryer mcp install`.

   The default model is Claude Sonnet 5, with the key in `ANTHROPIC_API_KEY`. To use another provider or a local model, choose it in Settings.

### A read-only identity

`identity create` makes a ServiceAccount that can only read, and leaves Secrets out. It uses your own access once, through `kubectl`. Add `--dry-run` to see the manifests first, or `--namespace NAME` (repeatable) to limit it to some namespaces.

```shell
kubescryer identity create --kubeconfig ~/.kube/config --context NAME
kubescryer clusters add NAME-kubescryer.kubeconfig
```

For usage over time, add `--prometheus NAMESPACE/SERVICE:PORT` to `identity create`, or to `clusters add` when you add your own kubeconfig. It names a Prometheus inside the cluster that also collects from kube-state-metrics, such as `monitoring/prometheus-operated:9090`.

The first command prints the name of the file it writes. That file holds a token, so delete it once the cluster is added. To revoke access, delete the `kubescryer` namespace.

### How it signs in

KubeScryer can use a token, a client certificate, or a sign-in plugin from your kubeconfig. It runs the plugin as `kubectl` does, and keeps the answer in memory until it expires. If your cloud sign-in has run out, it says so: sign in again in a terminal, such as with `aws sso login`, and retry. Plugins that ask questions in the terminal are not supported, and neither is `tokenFile`.

So far this has been tried with DigitalOcean's `doctl` on a real cluster. Reports about EKS, GKE and AKS are welcome.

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
| `KS_MCP_BIN` | `~/.kubescryer/bin/kubernetes-mcp-server` (`.exe` on Windows) | Your own copy of the Kubernetes MCP server. KubeScryer then downloads nothing. |
| `KS_WEB_DIST` | inside the Python package | The built web app |
| `KS_OTLP_ENDPOINT` | none | Where to send traces while the inspector is on, such as `http://127.0.0.1:4318/v1/traces`. They hold sizes, times and tokens, no content. |

## Security and privacy

- **Only the clusters you add.** `~/.kube/config` is never read unless you name it yourself.
- **One download.** The Kubernetes MCP server comes from its GitHub release, through your system's proxy if there is one. It is only used if its sha256 is the one in KubeScryer's code.
- **RBAC decides what it can read**, ConfigMaps and Secrets included. KubeScryer has no tool that changes anything. If the identity could do more than read, the header says so.
- **Secret values are the one exception.** KubeScryer shows a Secret's name, type and keys, and drops the values before anything reaches the model or the disk. `identity create` leaves Secrets out unless you add `--include-secrets`.
- **You can share less.** What is off in Settings is not read. References to it in other objects and messages are replaced by `[not shared]`: fields such as `secretName` reliably, free text such as event messages and command arguments on a best-effort basis. A chat that may already hold something you turn off can still be read, but not continued, because every follow-up sends the whole chat again.
- **Gaps are shown.** Access is checked before every list. Where the identity has no cluster-wide access, each namespace is read separately, and the ones it cannot read are named in the answer and under "Incomplete" in the header.
- **History needs Prometheus.** Everything else is the current state. KubeScryer queries it through the API server and only asks about namespaces the identity can read. Prometheus itself has no such limit, so the token could be used to read every namespace's metrics.
- **Data goes to the model provider.** Names, statuses, events, object specs, ConfigMaps and log lines that a question needs are sent to the configured model. You confirm this once per cluster, model and endpoint. Values that look like credentials are redacted on a best-effort basis, which is not a guarantee.
- **History is stored unencrypted** in `~/.kubescryer/kubescryer.db`. Cluster tokens and client certificates are stored next to it. What a sign-in plugin answers is kept in memory, and in a file for the Kubernetes MCP server while it looks something up.

Answers come from a language model and can be wrong. Check anything important before you act on it.

To report a security problem, see [SECURITY.md](SECURITY.md). Please do not open a public issue for it.

## Contributing

Bug reports, ideas and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to run the checks and how to get a free local test cluster. Planned enhancements are [GitHub issues](https://github.com/spenceclark/kube-scryer/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement).

## Design history

KubeScryer grew out of a [design document](docs/kubescryer-design-and-spikes.md) and a series of technical spikes. The [decision summary](spikes/DECISION.md) explains why it is built the way it is.

## Licence

[Apache License 2.0](LICENSE).

Kubernetes® is a registered trademark of The Linux Foundation. KubeScryer is an independent project, and is not affiliated with or endorsed by The Linux Foundation or the Kubernetes project.

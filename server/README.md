# KubeScryer

Ask a question about your Kubernetes cluster in plain language, and get an interactive visual answer: pod grids, resource charts, tables and info panels, drawn while the data comes in.

KubeScryer runs on your own computer and is read-only. A language model of your choice decides what to look up and how to show it. Your cluster's RBAC decides what it can see, and Secret values are always hidden.

[![Watch the KubeScryer demo video](https://raw.githubusercontent.com/spenceclark/kube-scryer/main/assets/demo-video.png)](https://youtu.be/NVq-_pUykJY)

## Install

You need Python 3.14, and an API key for a model provider or a local [Ollama](https://ollama.com/). Creating a read-only identity (optional, see step 3) also needs `kubectl` and, in practice, cluster admin access, once per cluster.

1. Install KubeScryer with [uv](https://docs.astral.sh/uv/), which also gets Python 3.14 if you don't have it, or with `pipx install kubescryer`.

   ```shell
   uv tool install kubescryer
   ```

2. Download the [Kubernetes MCP server](https://github.com/containers/kubernetes-mcp-server/releases/tag/v0.2.0) v0.2.0 for your system, which KubeScryer uses to read the cluster. It is a single program that needs no Node.js or other runtime, and is not part of this package. Check it against the sha256 on that page, and save it as `~/.kubescryer/bin/kubernetes-mcp-server` (with `.exe` on Windows). On macOS and Linux, make it executable with `chmod +x`.

3. Add a cluster. KubeScryer never reads `~/.kube/config` by itself. If your kubeconfig signs in with a token or an embedded client certificate, you can add it directly, and KubeScryer then has the same access as you:

   ```shell
   kubescryer clusters add ~/.kube/config --context NAME
   ```

   Otherwise, or to give KubeScryer read-only access of its own (recommended), create an identity for it first. Many managed clusters need this, because sign-in plugins are not supported.

   ```shell
   kubescryer identity create --kubeconfig ~/.kube/config --context NAME
   kubescryer clusters add NAME-kubescryer.kubeconfig
   ```

   `NAME-kubescryer.kubeconfig` holds a token, so delete it once the cluster is added.

4. Start the app:

   ```shell
   kubescryer serve
   ```

The default model is Claude Sonnet 5, with the key in `ANTHROPIC_API_KEY`. Choose another provider or a local model in Settings.

Names, statuses, events, object specs, ConfigMaps and log lines that a question needs are sent to the model you configure. Read [Security and privacy](https://github.com/spenceclark/kube-scryer#security-and-privacy) before you use it on a cluster that matters.

KubeScryer is at an early stage. It is developed on Windows, and has not been tried with a real cluster on macOS or Linux yet.

## More

[Documentation and source](https://github.com/spenceclark/kube-scryer) · [Issues](https://github.com/spenceclark/kube-scryer/issues) · [Apache License 2.0](https://github.com/spenceclark/kube-scryer/blob/main/LICENSE)

Kubernetes® is a registered trademark of The Linux Foundation. KubeScryer is an independent project, and is not affiliated with or endorsed by The Linux Foundation or the Kubernetes project.

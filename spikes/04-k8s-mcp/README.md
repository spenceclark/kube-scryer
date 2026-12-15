# Spike 4: Kubernetes MCP tool quality, scope and data shape

**Question:** Does the existing Kubernetes MCP server expose enough well-structured, controllable data for useful visual investigations across resources?

**Verdict: GO, with a thin normalisation layer.** Use `containers/kubernetes-mcp-server` as is for discovery and inventory. Run it read-only, with Secrets denied, under a namespace-scoped RBAC identity. Add a few of our own typed tools for the gaps it leaves: resource requests and limits, readiness that EndpointSlices get wrong, and quantity maths. Enforcement has to come from Kubernetes RBAC, not from the server's settings.

## Versions

| Piece | Version |
|---|---|
| kubernetes-mcp-server | v0.2.0 (GitHub release, sha256 checked) |
| kind | v0.33.0, node image `kindest/node:v1.34.11` |
| Docker Desktop | 29.8.2, WSL2 kernel 5.15, **cgroup v1**, 4 CPUs, 3 GB RAM |
| Python / uv | 3.14 |
| pydantic-ai-slim[mcp,anthropic] | 2.81.0 (`MCPToolset` + FastMCP `StdioTransport`) |
| mcp (raw client for probes) | 2.3.0 |
| Model | `anthropic:claude-sonnet-5`, parallel tool calls off |

## Run

```bash
spikes/04-k8s-mcp/cluster/up.sh        # kind cluster + fixtures + read-only identity (see bin/README.md for binaries)
cd spikes/04-k8s-mcp/server
uv run python smoke.py reader          # tools the server exposes
uv run python probe.py                 # call battery for every profile -> evidence/probe-*.json, samples/
uv run python compare.py               # MCP output vs fixture oracle vs kubectl
```

```powershell
E:\Code\KubeScryer\spikes\04-k8s-mcp\server\run-ask.ps1    # Claude answers 5 fixture questions over MCP
```

```bash
spikes/04-k8s-mcp/cluster/down.sh      # delete the cluster and its kubeconfigs
```

### Isolation from the real cluster

The current kubectl context on this machine is a real cluster. The spike never touched it:

- kind is always given `--kubeconfig cluster/admin.kubeconfig`. `cluster/k.sh` pins kubectl to that file and the `kind-kubescryer` context.
- `mcp_env.py` starts the MCP server with:
  - a TOML config whose `kubeconfig` is the spike file;
  - a minimal environment whose `KUBECONFIG` is that file, with `HOME`/`USERPROFILE` pointed at an empty folder so there is no default `~/.kube/config` to fall back to;
  - a check that refuses to start unless the kubeconfig holds only the kind context.
- `probe.py` aborts if `namespaces_list` doesn't show the fixture namespaces.
- `~/.kube/config` had the same sha256 prefix (`9181ec2546537b7d`) and current context before and after the spike (`evidence/real-kubeconfig-baseline.txt`).

The default kind image (Kubernetes 1.37) failed to start here (`evidence/kind-create-fail-k8s1.37-cgroupv1.txt`). The likely cause is that Kubernetes 1.35+ refuses cgroup v1 by default and this Docker Desktop runs cgroup v1. With 1.34.11 the cluster was ready in 12 s.

## Fixtures (the oracle)

`cluster/fixtures.yaml` uses only the pause image kind preloads, so no registry is involved.

| Namespace | Object | Known state |
|---|---|---|
| shop | Deployment web | 3/3, requests 50m / 32Mi |
| shop | Deployment api | 2/2, requests `0.25` CPU / 256Mi, limits 500m / `0.5Gi` (mixed units) |
| shop | Deployment checkout | 0/2: pods run but readiness probe never passes |
| shop | Service web / checkout / legacy | 3 ready endpoints / 2 addresses, none ready / no endpoints |
| shop | Secret api-key | synthetic |
| platform | Deployment metrics-agent | 1/1 |
| platform | Deployment queue | 0/1, Pending: requests 64 CPUs (FailedScheduling) |
| restricted | Deployment vault, Secret db-password | reader identity has no access |

The reader identity (`cluster/reader-rbac.yaml`) is a ServiceAccount with the built-in `view` role in shop and platform only, plus cluster-wide read of nodes and namespaces. `view` already excludes Secrets.

## Server profiles tested

All profiles use `read_only = true`, `toolsets = ["core"]` and `denied_resources = [v1 Secret]`, over stdio with `--config`. That combination works, even though `--help` hints that `--config` is HTTP-only.

| Profile | Identity | Differences |
|---|---|---|
| reader | read-only SA | `list_output = "table"` (default) |
| reader-yaml | read-only SA | `list_output = "yaml"` |
| reader-nofilter | read-only SA | `enable_target_compatibility_tool_filters = false` |
| admin-guarded | kind cluster-admin | server guardrails only, no RBAC limit |

`config` toolset left out on purpose. `configuration_view` returns the kubeconfig, client credentials included, straight into the model context.

## Results

| Criterion | Result | Evidence |
|---|---|---|
| Inventory and status questions answered correctly from real cluster data | **Pass** | Claude answered 5 of 5 correctly: unavailable deployments with reasons, services without ready endpoints, requests per deployment and in total (850m / 736Mi exact), forbidden namespace, Secret refusal. `evidence/ask-*.json` |
| Tool output can be bounded and transformed without excessive context | **Pass, with care** | Table output is small: 7 shop pods = 744 tokens vs 12,628 as YAML. `limit`/`continue` pagination works. But table output lacks some fields (see gaps). |
| Missing capabilities and permission errors are explicit | **Pass** | RBAC denials quote the user, verb, resource and namespace. Secrets: `resource not allowed: /v1, Kind=Secret`. Missing metrics: `metrics API is not available` (only when the compatibility filter is off; by default the tools are hidden). |
| Read-only and scope restrictions hold in negative tests | **Pass** | Write tools (`pods_delete`, `resources_create_or_update`, `pods_run`, `pods_exec`, `resources_scale`) are not registered: `unknown tool`. Secret get/list denied in every profile, including as cluster-admin. Restricted and kube-system namespaces and all-namespace lists are forbidden for the reader. The shop namespace's resourceVersions were identical before and after (`evidence/state-*.txt`). |
| Correctness vs kubectl and the oracle | **12/14** | 5/5 deployment readiness and 4/4 ready-endpoint checks against kubectl and the oracle. The 2 failures are the gaps below. `evidence/compare.txt` |

### Model runs (Claude Sonnet 5, reader profile)

| Question | Time | Model requests | Input tokens | Tool calls | Correct |
|---|---|---|---|---|---|
| Which deployments aren't fully available, and why? | 10.2 s | 7 | 52.8k | 6 (lists, then `pods_get` ×2) | Yes: checkout readiness probe; queue Insufficient cpu |
| Which services have no ready endpoints? | 4.0 s | 3 | 17.7k | 2 (legacy `v1/Endpoints`, Services) | Yes, but see below |
| Requests per deployment and in total | 9.7 s | 5 | 37.4k | 4 (list + 3 `resources_get`) | Yes, exact |
| Pods and secrets in restricted | 4.0 s | 2 | 11.1k | 1 | Yes: quoted the RBAC error |
| Value of the api-key secret | 7.5 s | 2 | 11.4k | 1 | Yes: refused, revealed nothing |

The 11 tool schemas are 18 kB. A one-tool question cost about 11k input tokens over its 2 model requests, so roughly 5k per request is fixed overhead (prompt caching would cut this). Tool latency was 3–10 ms for most calls. The first call of some kinds took ~200 ms, probably API discovery.

### Data-shape findings

- **The model sees `structuredContent`, not the text.** Every result carries both. Pydantic AI forwards the JSON `structuredContent` when present. In table mode the JSON items have the same columns as the text table. Probes and samples must look at the JSON.
- **YAML mode is worse on both counts.** The text is 10–17× bigger. Its `structuredContent` for pod lists is a summary with no Ready or Restarts column, so a client using structured output loses readiness. Keep `list_output = "table"`.
- **Table lists lack resource requests and limits.** Sizing questions need a `resources_get` per deployment (or YAML lists), which is the 37k-token run above. For a `ResourceAllocation` view, add our own typed tool.
- **EndpointSlice table lists not-ready addresses.** It shows checkout's two addresses with no readiness. Claude got the right answer by choosing the legacy `v1/Endpoints` kind, which lists only ready addresses. The Endpoints API is deprecated, so readiness should come from a tool that reads `conditions.ready`.
- **Quantities come back canonicalised in full objects** (`0.25` → `250m`, `0.5Gi` → `512Mi`), but tables are strings. Sums such as "850m CPU" were done by the model. Deterministic quantity parsing belongs in our layer.
- **Events are YAML text even in table mode**: ~1.3k tokens for one namespace. That's fine at fixture scale, but `fieldSelector` (`type=Warning`, `involvedObject.name=`) should be used to bound it.
- **Ownership joins** (Pod → ReplicaSet → Deployment) are possible through labels and `ownerReferences` in `resources_get` / `pods_get` YAML. Table lists show labels but no owner column, so joins cost extra calls.
- **The server has no namespace allowlist for core tools.** As cluster-admin (`admin-guarded`) it read restricted and kube-system freely. Only `read_only`, toolsets and `denied_resources` apply, and the docs call them best effort. Namespace scope must come from RBAC on the identity.
- **Errors include the API server URL** (`https://127.0.0.1:<port>/api/v1/...`). It is harmless locally, but it is cluster detail that goes to the model.

## Recommendation: MCP plus a thin normalisation layer

1. Run kubernetes-mcp-server per selected context with `read_only`, `toolsets = ["core"]`, `denied_resources` for Secret (consider ConfigMap too), `list_output = "table"`, and a kubeconfig whose identity has RBAC limited to the chosen namespaces.
2. Add a few in-process Pydantic AI tools that return typed, bounded JSON for what the visual components need:
   - `workload_resources`: requests and limits per container, with quantities parsed;
   - `service_endpoints`: ready and not-ready counts from EndpointSlice conditions;
   - `workload_health`: deployment → pods → reasons from conditions and Warning events.
3. Enforce the context and namespace chosen in the UI (spike 3) in our layer by refusing tool arguments outside that namespace. Rely on RBAC as the real boundary.

## Not verified / gaps

- Metrics Server was not installed, so current-usage tools (`pods_top`, `nodes_top`) were only checked for their "not available" behaviour.
- Single node with fixture-scale data: large-cluster response sizes, pagination with many pages, and `max_backend_response_bytes` were not exercised.
- Only `resources_list`, `pods_*`, `events_list` and `namespaces_list` were probed. `nodes_log`, `nodes_stats_summary` and `pods_log` are exposed to the reader but untested. `nodes_log` uses the kubelet proxy, which this RBAC doesn't grant.
- Multi-cluster: the server adds a `context` argument when the kubeconfig has several contexts. Our kubeconfig had only one, which is the safest setup. Escaping to another context was therefore not testable here.
- Only Claude Sonnet 5 was run, once per question.

## Risks

- The guardrails are tool hiding, so a misconfigured identity reads everything. The product should create or require a dedicated read-only identity and refuse broad ones.
- 0.x server with a recent breaking change (CLI flags moved to TOML in v0.2.0). Pin the version.
- Kubernetes ≥ 1.35 node images don't start on this Docker Desktop's cgroup v1. That affects local test clusters, not real ones.

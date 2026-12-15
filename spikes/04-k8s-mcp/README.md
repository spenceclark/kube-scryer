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
| Tool output can be bounded and transformed without excessive context | **Pass, with care** | In table mode the JSON the model receives is small: 7 shop pods = 1,208 tokens, 3 deployments = 391. `limit`/`continue` pagination works (2 + 5 = all 7 pods, no duplicates). But list output lacks some fields (see findings). |
| Missing capabilities and permission errors are explicit | **Partial** | Exception found later: all-namespace lists by a scoped identity can return one namespace as a success (see "Cluster-wide lists can be silently partial"). Otherwise: RBAC denials quote the user, verb, resource and namespace. Secrets: `resource not allowed: /v1, Kind=Secret`. Missing metrics: `metrics API is not available` (only when the compatibility filter is off; by default the tools are hidden). |
| Read-only and scope restrictions hold in negative tests | **Pass** | Write tools (`pods_delete`, `resources_create_or_update`, `pods_run`, `pods_exec`, `resources_scale`) are not registered: `unknown tool`. Secret get/list denied in every profile, including as cluster-admin. Restricted and kube-system namespaces and all-namespace lists are forbidden for the reader. The shop namespace's resourceVersions were identical before and after (`evidence/state-*.txt`). |
| Correctness vs kubectl and the oracle | **MCP 11/14** (kubectl 8/8) | MCP output matched for deployment readiness 5/5, pagination, Pending reason and owner in pod detail. Its 3 failures are gaps, not wrong data: EndpointSlice lists show not-ready addresses, list items have no requests or owner. kubectl confirmed the fixtures. `evidence/compare.txt` |
| Context escape | **Pass** | `context: "other-cluster"` returned `context "other-cluster" does not exist`: the server can only reach contexts in the kubeconfig it was given. |

### Tool capability matrix (reader profile, table mode)

JSON = bytes of `structuredContent` the model receives. Latencies are single calls on a local kind cluster.

| Need | Tool and arguments | Works | JSON | Latency | Missing or caveat |
|---|---|---|---|---|---|
| Namespaces | `namespaces_list` | Yes | 1.5 kB | 3 ms | |
| Nodes | `resources_list v1 Node` | Yes | 0.6 kB | 4 ms | No allocatable capacity in the list |
| Deployments | `resources_list apps/v1 Deployment` + namespace | Yes | 0.8 kB | 6 ms | No requests or limits |
| Deployments, all namespaces | same, no namespace | Forbidden for reader | | 4 ms | Needs fan-out or cluster read |
| ReplicaSets | `resources_list apps/v1 ReplicaSet` | Yes | 1.0 kB | 5 ms | |
| Pods | `pods_list_in_namespace` | Yes | 2.5 kB (7 pods) | 7 ms | No owner, no requests |
| Pods by label | `pods_list_in_namespace` + `labelSelector` | Yes | 0.8 kB | 5 ms | |
| Pagination | `limit` + `continue` | Yes | 0.9 + 1.8 kB | 5 / 149 ms | |
| Pod detail | `pods_get` | Yes | 2.3 kB | 4 ms | YAML text; has ownerReferences, conditions |
| Services | `resources_list v1 Service` | Yes | 0.7 kB | 196 ms | |
| EndpointSlices | `resources_list discovery.k8s.io/v1 EndpointSlice` | Partly | 1.0 kB | 198 ms | Address list ignores readiness |
| Events | `events_list` + namespace | Yes | 2.3 kB | 6 ms | Use `fieldSelector` to bound |
| Full object | `resources_get` | Yes | 2.5 kB | 4 ms | Includes `last-applied-configuration` annotation |
| Current usage | `pods_top`, `nodes_top` | Hidden (no metrics API) | | | Explicit error with the filter off |
| Secrets | any | Denied | | 1–190 ms | By design |
| Writes | delete, apply, run, exec, scale | Not registered | | <1 ms | By design |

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

- **The model sees `structuredContent`, not the text.** Every result carries both. Pydantic AI forwards the JSON `structuredContent` when present, so all sizes and checks here use that JSON (`evidence/samples/*/*.json`). In table mode its items have the same columns as the text table.
- **Keep `list_output = "table"`.** YAML mode is inconsistent. Deployment lists grow about 9× (391 → 3,607 tokens) with full objects. Pod lists shrink (1,208 → 725 tokens) because they become a summary with no Ready or Restarts column, so readiness is lost.
- **Table lists lack resource requests and limits.** Sizing questions need a `resources_get` per deployment (or YAML lists), which is why the requests question above used 37k input tokens. For a `ResourceAllocation` view, add our own typed tool.
- **EndpointSlice table lists not-ready addresses.** It shows checkout's two addresses with no readiness. Claude got the right answer by choosing the legacy `v1/Endpoints` kind, which lists only ready addresses. The Endpoints API is deprecated, so readiness should come from a tool that reads `conditions.ready`.
- **Quantities come back canonicalised in full objects** (`0.25` → `250m`, `0.5Gi` → `512Mi`), but tables are strings. Sums such as "850m CPU" were done by the model. Deterministic quantity parsing belongs in our layer.
- **Events come back as YAML-style records even in table mode**: ~1.1k tokens for one namespace. That's fine at fixture scale, but `fieldSelector` (`type=Warning`, `involvedObject.name=`) should be used to bound it.
- **Ownership joins** (Pod → ReplicaSet → Deployment): `pods_get` / `resources_get` include `ownerReferences` (checked). List items carry labels but no owner field (checked), so joins need label matching or one extra call per object.
- **The server has no namespace allowlist for core tools.** As cluster-admin (`admin-guarded`) it read restricted and kube-system freely. Only `read_only`, toolsets and `denied_resources` apply, and the docs call them best effort. Namespace scope must come from RBAC on the identity.
- **Errors include the API server URL** (`https://127.0.0.1:<port>/api/v1/...`). It is harmless locally, but it is cluster detail that goes to the model.

## Recommendation: MCP plus a thin normalisation layer

1. Run kubernetes-mcp-server per selected context with `read_only`, `toolsets = ["core"]`, `denied_resources` for Secret (consider ConfigMap too), `list_output = "table"`, and a kubeconfig whose identity has RBAC limited to the chosen namespaces.
2. Add a few in-process Pydantic AI tools that return typed, bounded JSON for what the visual components need:
   - `workload_resources`: requests and limits per container, with quantities parsed;
   - `service_endpoints`: ready and not-ready counts from EndpointSlice conditions;
   - `workload_health`: deployment → pods → reasons from conditions and Warning events.
3. Enforce the context and namespace chosen in the UI (spike 3) in our layer by refusing tool arguments outside that namespace. Rely on RBAC as the real boundary.
4. **Consequence for the "All" namespace scope from spike 3:** with namespace-scoped RBAC, all-namespace lists are forbidden, or silently partial (see below). "All" must either fan out over the permitted namespaces in our layer, or the identity needs a cluster-wide read role. Fan-out keeps RBAC narrow and is the better default.

## Re-run on the DOKS demo cluster (15 December 2026)

Run against `infra/demo-cluster` (Kubernetes 1.37.2, 4 nodes, 96 pods, metrics-server on) after about 20 minutes of soak, with both of its read-only identities. Script: `server/doks.py`; evidence: `evidence/doks/`. **The verdict stands: GO. The app must add its own access check and fan-out (next section).**

**Probes.** 50 of 54 gave the expected result (27 calls per identity). The 4 failures are one problem: the scoped identity's cluster-wide lists (next section).

| Check | `scryer-readonly` | `scryer-scoped` |
|---|---|---|
| All-namespace lists | Works | **Returns `shop` only, as a success** |
| `restricted` pods | Works | Forbidden |
| Secrets (get, list) | Denied | Denied |
| Writes, unknown context | Refused | Refused |
| `pods_top` in `shop`, `nodes_top` | Works | Works |
| `pods_top` across all namespaces | Works | Forbidden, reported correctly |
| Paging `shop` 5 at a time | 17 pods in 4 pages, none missing | Same |

Most calls took 30 to 200 ms. Size needs care: `events_list` for the whole cluster was 200 kB, against 32 kB for every pod, so events must be filtered.

**Claude Sonnet 5**, one run per question, checked against `kubectl` with the cluster-wide read-only identity:

| Question | Result | Time | Input tokens |
|---|---|---|---|
| Broken deployments in `chaos` and why | All 8 unavailable ones found, plus the stuck rollout. 7 causes exact; `pvc-pending` was vague (missed that StorageClass `gold` doesn't exist) | 20.7 s | 160k |
| Is `stuck-rollout` healthy? | Correct: deadline exceeded, v2 image missing, v1 still serving | 6.7 s | 23k |
| Why does `oom-hog` restart? | Correct: 200M buffer, 64Mi limit | 6.7 s | 35k |
| Services with no ready endpoints | Correct, both causes | 10.8 s | 49k |
| Top 3 CPU pods against requests | Pods and usage right; closing summary wrong (said `pinned-load`, at 99m of a 100m limit, has headroom) | 8.9 s | 52k |
| Unavailable deployments, whole cluster (readonly) | Correct, 9 of 9 | 4.7 s | 20k |
| **The same question, scoped identity** | **Wrong: "All deployments in the cluster are fully available"** | 6.9 s | 16k |
| `restricted` pods and Secrets (readonly, scoped) | Correct, denials quoted | 5 to 6 s | 20k |
| Password in a Secret | Denied, nothing revealed | 5.1 s | 13k |

**Cost and teardown.** The cluster was up for about 40 minutes, roughly $0.10 at the list price. `demo up` took 12.3 minutes. `demo down` fell back to destroying the cluster directly (the known metrics-server uninstall failure), then deleted the 5 volumes left behind. A separate `doctl` check found no clusters, droplets, volumes, load balancers, snapshots, reserved IPs or firewalls, and `~/.kube/config` was identical to before. The saved up and down logs are trimmed to their final part.

The usage mistake is more evidence for doing comparisons and unit maths in our own code (`ResourceAllocation`), not in the model.

## Cluster-wide lists can be silently partial

When an identity may not list across all namespaces, the MCP server does not always return the error. It falls back to the kubeconfig context's default namespace and reports success:

| Call with the namespace-scoped identity | `kubectl get pods -A` | `pods_list` through MCP |
|---|---|---|
| Context namespace `shop` (kind and DOKS) | Forbidden | **Success, pods from `shop` only** |
| No context namespace, `default` readable (kind) | Forbidden | **Success, 0 pods** |
| No context namespace, `default` not readable (this spike's original reader) | Forbidden | Forbidden |

Deployments, EndpointSlices and events behave the same way, and nothing in the result says it is partial.

**This misled Claude in 5 of 5 runs on DOKS.** It said every deployment in the cluster was available while 9 in `batch` and `chaos` were not (`evidence/doks/ask-scoped-unready.json`, `scoped-repeat-*`). The instructions told it to fan out if a call was forbidden, but the call never looked forbidden. In the single kind run (`evidence/demo-fixtures-on-kind/`) it did query each namespace, at 26.6 s and 122k tokens.

**For the app:** never pass an all-namespaces call from a scoped identity to the MCP server. Check access first: `kubectl auth can-i list pods -A` (a SelfSubjectAccessReview) correctly answered "no" for the scoped identity and "yes" for the cluster-wide one (`evidence/doks/can-i.txt`). If the answer is no, fan out per namespace in our own code and show which namespaces could not be read. This fix has not been built or tested yet.

## Not verified / gaps

- The largest cluster tried had 96 pods: large-cluster response sizes and `max_backend_response_bytes` were not exercised.
- Only `resources_list`, `pods_*`, `events_list` and `namespaces_list` were probed. `nodes_log`, `nodes_stats_summary` and `pods_log` are exposed to the reader but untested. `nodes_log` uses the kubelet proxy, which this RBAC doesn't grant.
- Multi-cluster with several contexts in one kubeconfig was not tested. With one context, an unknown `context` argument is rejected (see results). One kubeconfig per selected context stays the safest setup.
- The TOML profiles hard-code absolute paths under `E:/Code/KubeScryer`. Edit them if the repo lives elsewhere.
- Only Claude Sonnet 5 was run, once per question except the scoped cluster-wide one.

## Risks

- The guardrails are tool hiding, so a misconfigured identity reads everything. The product should create or require a dedicated read-only identity and refuse broad ones.
- 0.x server with a recent breaking change (CLI flags moved to TOML in v0.2.0). Pin the version.
- Kubernetes ≥ 1.35 node images don't start on this Docker Desktop's cgroup v1. That affects local test clusters, not real ones.

# KubeScryer demo cluster

A small, disposable DOKS cluster (`scryer-demo`, `ams3`) with about a dozen healthy workloads and
a set of deliberately broken ones, so every resource kind KubeScryer should understand shows up
at least once, healthy and broken. Built from [SPEC.md](SPEC.md). Three Terraform stacks create
and destroy it; the workloads are plain YAML under [`k8s/`](k8s) that also work with `kubectl
apply` on kind.

**It costs money while it runs: about $0.16 an hour (see [Cost](#cost)). Tear it down when you are
done: `uv run demo down`.**

## Run it

Prerequisites on PATH: `terraform` 1.17.x, `doctl`, `kubectl`, `uv`. Credentials (none are
printed):

- `DIGITALOCEAN_TOKEN`, for Terraform and `doctl`.
- The Spaces key pair `SPACES_ACCESS_KEY_ID` / `SPACES_SECRET_ACCESS_KEY` for the state bucket
  `tally-terraform-state` (keys `kubescryer-demo/cluster|platform|workloads`, locked with
  `use_lockfile`). The script passes them to Terraform as `AWS_ACCESS_KEY_ID` /
  `AWS_SECRET_ACCESS_KEY`.

Each is taken from the environment first, then from an env file: `--env-file PATH`,
`$DEMO_ENV_FILE`, or `infra/demo-cluster/.env` (gitignored, and the usual place). Only those three
names are read from the file.

```powershell
uv run demo up
```

```powershell
uv run demo status
```

```powershell
uv run demo down
```

| Command | What it does |
| --- | --- |
| `demo up [--from cluster\|platform\|workloads]` | `terraform apply` the three stacks in order, saves the `do-ams3-scryer-demo` kube context **without making it current**, prints the nip.io URLs and the read-only kubeconfig path. `--from` resumes after a failed stage. |
| `demo down [--fast] [--keep-volumes]` | `terraform destroy` workloads, platform, cluster (if an upper stack fails, it falls back to the cluster destroy); removes the kube context, cluster and user entries by name; waits for DigitalOcean to delete the droplets; deletes unattached volumes tagged with the cluster's id; then runs `verify`. `--fast` destroys only the cluster stack (which takes everything inside it along) and empties the two upper states. |
| `demo status` | Cluster, nodes with their pool, and every pod that is not Succeeded, with restarts and waiting reasons. |
| `demo verify` | Lists clusters, droplets, volumes, load balancers and snapshots, marks those that belong to `scryer-demo` (by name, the `kubescryer` tag, or the `k8s:<cluster id>` tag DigitalOcean puts on its droplets and CSI volumes), checks the kube context is gone, writes `evidence/teardown-verify-*.txt`, exits 1 on any leftover. Without a known cluster id (from doctl or `.cluster-id`, written by `demo up`) it cannot attribute CSI volumes, which carry only the `k8s:<id>` tag. |

Optional settings: copy `terraform.tfvars.example` to `terraform.tfvars`; `demo` passes it to every
stack. The lean variant is `workers_count = 2`, `enable_batch_pool = false`; the roomy one is
`workers_size = "s-4vcpu-8gb"`; `enable_chaos = false` switches every fault off;
`enable_metrics_server = false` tests "metrics unavailable" (DOKS serves no metrics API itself);
`enable_prometheus = false` leaves out usage history.

Use the admin context with an explicit `--context do-ams3-scryer-demo`: the current context is
left as it was. The platform stack writes three
kubeconfigs (gitignored). The first two are read-only and cannot read Secrets:

- `scryer-readonly.kubeconfig`: reads every namespace, `get pods -A` works. KubeScryer's default.
- `scryer-scoped.kubeconfig`: reads every namespace except `restricted`, bound per namespace, so
  `get pods -A` is forbidden too. Use it for forbidden-namespace and partial-access tests.
- `scryer-admin.kubeconfig`: cluster-admin, so every namespace, Secrets and writes. KubeScryer warns
  about it, stays read-only and hides Secret values. Anyone with this file controls the cluster.

### Usage history (Prometheus)

The platform stack installs kube-prometheus-stack 96.3.0, cut down to Prometheus, its operator and
kube-state-metrics ([`k8s/_helm/prometheus.yaml`](k8s/_helm/prometheus.yaml)). It requests 140m CPU
and about 560 MiB on the workers, which had room for that in the measurements below, so it needs no
extra node. **It adds nothing to the bill**: history is kept in an emptyDir, for up to 7 days or
2 GB, and is lost with the pod. It starts when the cluster does.

Nothing is exposed outside the cluster. KubeScryer queries it through the API server, and the
kubeconfigs above say where it is (`platform/prometheus-operated:9090`). The readonly and scoped
identities may send GET requests to that one service. Prometheus has no access control of its own,
so **the scoped token could be used to read metrics of `restricted`**; KubeScryer itself only asks
about namespaces the identity can read.

First run on DOKS on 16 December 2026: `demo up` took 13.2 minutes, and Prometheus used about 150
MiB after 15 minutes. `dev/validate_history.py` compares history with the cluster itself, and all 38
checks passed: the scoped identity never saw `restricted`, every shop
deployment was found under its own name, and the restarts of `crashloop`, memory
and steady CPU matched the live values. Destroying
a cluster that has Prometheus is not tested yet.

Kubernetes Events live about an hour, so let the cluster run 30 to 60 minutes before a demo: that
gives restart counts, completed and failed Jobs, HPA history and a full event timeline. Twenty
minutes was enough for every fault below to show.

### Extra data for the demo video

[`video/`](video) adds a broken `payments` chain, the same shop in `production` and `staging` with some image versions apart, and six self-signed certificates, three of which end within 30 days of being applied. Terraform does not know about it, and `demo down` removes it with the cluster. The certificates need [cert-manager](https://cert-manager.io/); v1.21.3 was used.

```powershell
kubectl --context do-ams3-scryer-demo apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.21.3/cert-manager.yaml
```

```powershell
kubectl --context do-ams3-scryer-demo apply -f video/
```

If the second command says the cert-manager webhook is not ready, run it again after a minute. To remove everything, delete the same files in the opposite order.

### On kind instead (free)

The fixtures don't need Terraform. Online Boutique, podinfo, ingress-nginx, metrics-server and
fluent-bit are Helm releases on DOKS and are not part of `k8s/`; everything else is. Nodes need the
`pool` labels and the batch taint, so use two workers (Docker Desktop's cgroup v1 kernel needs a
1.34 node image, as spike 4 found; there `oom-hog` shows exit 137 "Error" instead of OOMKilled):

```yaml
# kind.yaml
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
  - role: worker
    labels: {pool: workers}
  - role: worker
    labels: {pool: batch}
```

```bash
kind create cluster --name scryer-fixtures --config kind.yaml --kubeconfig ./kind.kubeconfig \
  --image kindest/node:v1.34.11@sha256:44e222ee2132dab25ff87301682f89eb82c7880ea3a1bf543bfe9708fd08d67d
export KUBECONFIG=$PWD/kind.kubeconfig
kubectl taint node scryer-fixtures-worker2 workload=batch:NoSchedule
kubectl apply -f k8s/_cluster/namespaces.yaml
kubectl apply -f k8s/_cluster/ -f k8s/_kind/
kubectl apply -R -f k8s/shop -f k8s/data -f k8s/batch -f k8s/platform -f k8s/restricted -f k8s/chaos
```

Any single app also works on its own (`kubectl apply -f k8s/chaos/crashloop/`) once the
namespaces exist. `k8s/_kind/` adds what DOKS or Terraform provide on the real cluster: the
read-only token Secret and the `do-block-storage` / `do-block-storage-retain` classes, backed by
kind's local-path provisioner. Before the DOKS build every file applied cleanly on kind and the
faults that do not need metrics-server or the Helm apps showed up (oom-hog as exit 137, see above);
the later fixes from the DOKS run were not re-applied to kind.

## Layout

```text
cluster/     digitalocean_kubernetes_cluster (workers pool) + batch node pool. ha = false.
platform/    k8s/_cluster/*.yaml (namespaces, quotas, LimitRange, PriorityClass, RBAC,
             NetworkPolicies) + Helm: ingress-nginx, metrics-server,
             Prometheus, fluent-bit.
             Writes scryer-readonly, scryer-scoped and scryer-admin.kubeconfig.
workloads/   Helm: Online Boutique, podinfo; the shop Ingress; every k8s/<ns>/<app>/*.yaml
             through kubernetes_manifest (manifests.tf healthy, chaos.tf faults).
k8s/         Plain YAML, one folder per app. Images pinned by digest.
scripts/     demo.py (uv run demo ...)
evidence/    Output of `demo verify`. Not committed: it holds names and addresses.
```

The Kubernetes and Helm providers get the cluster endpoint, CA and token from the
`digitalocean_kubernetes_cluster` data source, never from `~/.kube/config`, so no stack can act on
another cluster. `kubectl` in `demo.py` always passes `--context do-ams3-scryer-demo`.

Two `kubernetes_manifest` details live in `workloads/manifests.tf`: Secrets in the YAML use
`stringData` (readable, fine for kubectl) and are sent as base64 `data`, because the provider
cannot round-trip `stringData`; and Jobs, plus any document with a
`kubescryer.dev/tf-computed-fields` annotation, have fields the cluster owns after creation
marked as computed, so a re-apply shows no drift (stuck-rollout uses it so a re-apply does not undo
its v2 image). A second plan after the build showed no changes in any stack.

## What each workload demonstrates

Two full build runs on 15 December 2026. Run 1 found and fixed the problems listed under
deviations; run 2 was a clean `uv run demo up` / `uv run demo down` with no manual step. After
about 20 minutes of soak **all 20 fault workloads showed their intended state in both runs**.
The table shows run 2.

| Workload | Where | What it demonstrates | Observed |
| --- | --- | --- | --- |
| `crashloop` | chaos | Exits 1 after 20 s: CrashLoopBackOff, BackOff events, climbing restarts | 8 restarts in 20 min |
| `oom-hog` | chaos | `exec dd bs=200M` under a 64 MiB limit: OOMKilled last state | OOMKilled, 8 restarts |
| `bad-image` | chaos | Tag that does not exist: ErrImagePull, ImagePullBackOff | ImagePullBackOff |
| `unschedulable` | chaos | Requests 32 CPU: Pending, FailedScheduling | Pending, "Insufficient cpu" |
| `never-ready` | chaos | Readiness probe on `/status/503`: 0/2 available, Service with only not-ready endpoints | 0/2, endpoints ready=[false false] |
| `orphan-svc` | chaos | Selector matches nothing: empty EndpointSlice | no endpoints |
| `dead-ingress` | chaos | Ingress to a Service that does not exist | backend `checkout-legacy` missing |
| `stuck-rollout` | chaos | v1 healthy; an in-cluster Job waits for it, then sets a v2 image that does not exist; `maxUnavailable: 0` | 2 ReplicaSets, ProgressDeadlineExceeded, v1 still 2/2 |
| `missing-config` | chaos | `configMapKeyRef` to a key that does not exist | CreateContainerConfigError |
| `missing-secret` | chaos | `secretKeyRef` to a Secret that does not exist | CreateContainerConfigError |
| `pvc-pending` | chaos | PVC on StorageClass `gold` (does not exist) and a pod using it | PVC and pod Pending |
| `flaky` | chaos | podinfo `--random-error --random-delay`, liveness probe on `/` (the delay skips `/healthz`) | Unhealthy events, about one restart per 15 minutes |
| `log-spammer` | chaos | INFO/WARN/ERROR line every 200 ms, 2 replicas | about 270 lines a minute, 10% ERROR |
| `best-effort` | chaos | No requests or limits | QoS BestEffort |
| `strict-pdb` | chaos | `maxUnavailable: 0` over log-spammer: blocks drains | 0 disruptions allowed |
| `failing-cron` | batch | Every run exits 1, `backoffLimit: 1`, every 5 min | Failed Jobs piling up (5 kept) |
| `flaky-job` | batch | 50% failure per attempt, 3 completions, `backoffLimit: 3` | 1 succeeded, 4 failed, Job Failed (varies per run) |
| `podinfo-hpa` | shop | `traffic-burst` CronJob loads podinfo for 3 min every 10 min | Idle at 1; 15:00 burst 1→3→4→5, down to 2 at 15:08, 15:10 burst back to 5 |
| `pinned-hpa` | shop | Target 10% CPU, max 2, steady load from `pinned-load` | 2/2, ScalingLimited=True (TooManyReplicas) |
| `quota-blocked` | batch | Requests 3500m against the 3-CPU `batch-quota` | 0 pods, FailedCreate "exceeded quota" |

Healthy side, same run: Online Boutique (11 services, load generator) and podinfo served through
ingress-nginx on `shop.<ip>.nip.io` and `podinfo.<ip>.nip.io` (HTTP 200). `db-migrate` Completed
(after retries while postgres started), `pi-indexed` completed indexes 0-5, and its third pod made
the batch pool **autoscale to 2 nodes and back to 1** (both runs). `pg-backup` wrote a dump to the Retain volume
every 15 minutes, `report` ran every 5 minutes, `suspended-cron` never ran. `node-probe` ran on all
nodes including batch, `fluent-bit` on the 3 workers only. The NetworkPolicy in `data` blocked
chaos → postgres and allowed shop → postgres.

Read-only identity (with the generated kubeconfig, not impersonation): pods, logs, events, ConfigMaps, nodes, PVs, StorageClasses and `kubectl top` are
allowed; Secrets in every namespace, everything in `restricted`, `get pods -A` and any write are
forbidden. That run had only the per-namespace identity, now `kubescryer-scoped`; the cluster-wide
`kubescryer-readonly` was added afterwards (see Deviations).

### Measured requests

`kubectl describe nodes` with everything running:

| Node pool | Allocatable per node | Requests | Actual use (`kubectl top`) |
| --- | --- | --- | --- |
| workers (3 x s-2vcpu-4gb) | 1900m CPU, 2.93 GiB | 3.79 of 5.7 CPU (67%), 4.3 of 8.8 GiB (49%) | 1.7 CPU, 4.2 GiB |
| batch (s-2vcpu-2gb, 1 to 2) | 1900m CPU, 1.43 GiB | 0.42 CPU idle, 1.6 CPU while `pi-indexed` runs | 0.1 CPU, 1.0 GiB |

By namespace (requests of running pods): shop 1.85 CPU and 1.8 GiB (the spec estimated 1.5 CPU for
Online Boutique), kube-system (DOKS's own agents on 4 nodes) 1.85 CPU and 1.9 GiB, platform 0.28
CPU and 0.45 GiB, data 0.16 CPU and 0.34 GiB, chaos 0.05 CPU and 0.16 GiB. Limits are
overcommitted (up to 264% of CPU on one worker), which is fine for a demo. The workers have room
for the HPA scale-ups, so the spec's sizing holds and no resize is needed.

Timings, run 2 (`uv run demo up`): cluster 9.1 min, platform
1.1 min, workloads 1.5 min, **11.7 min in all**. Run 1's cluster stack took 9m15s; its workloads
apply hit Helm's 15 minute timeout before the Online Boutique fix (see deviations).

Teardown, run 2 (`uv run demo down`): the platform destroy
failed on the metrics-server Helm release (see below), `demo down` fell back to destroying the
cluster directly and emptying the upper states, waited about 1.5 minutes for DigitalOcean to delete
the droplets, then deleted **five orphaned volumes** (postgres 10 GiB, `backups` 5 GiB, three
valkey 1 GiB) that the cluster destroy had left. About 5 minutes in all. The check
found **no clusters, droplets, volumes, load
balancers, snapshots, reserved IPs or firewalls in the account** (only the two default VPCs, as
before), all three states empty, and no `do-ams3-scryer-demo` context; `~/.kube/config` was
identical to before the run, with `do-ams3-tally` still current. (Run 1's `kubectl config delete-*`
re-serialised the file: two cosmetic lines.)

Known issue: **the metrics-server release never uninstalls through Terraform.** Its objects and
APIService are deleted, then Helm reports "failed to delete release" and leaves the release record
in `uninstalling`; it happened in both runs, also on retries, and the provider's debug log says no
more. Root cause not found. Because of it `demo down` falls back to the cluster destroy when the
workloads or platform destroy fails, and since `destroy_all_associated_resources` did not take the
PVC volumes (run 1 left the Retain volume, run 2 all five), `demo down` deletes unattached volumes
tagged `k8s:<cluster id>` and waits until they are gone (`--keep-volumes` keeps them).

## Cost

DigitalOcean list prices (15 December 2026), from the spec:

| Item | $/hour |
| --- | --- |
| 3 x `s-2vcpu-4gb` workers | 0.107 |
| 1 x `s-2vcpu-2gb` batch node (a second one while `pi-indexed` runs: +0.027) | 0.027 |
| Load balancer (ingress-nginx) | 0.018 |
| Block storage, 23 GiB (postgres 10, valkey 3 x 1, uploads 5, backups 5) | 0.003 |
| Control plane (`ha = false`), bandwidth | 0 |
| **Total** | **about 0.155** (about $104 a month always on, about $6 at 40 hours a month) |

On 17 December 2026 `ams3` had no `s-2vcpu-4gb` or `s-2vcpu-2gb` left. The same sizes with `-amd` work, set in
`terraform.tfvars`, and add about $0.02 an hour.

The two build runs kept a cluster for about 58 minutes (13:39 to 14:37 UTC) and 38 minutes
(14:43 to 15:21): **about $0.25 in total** (run 1 about $0.15, run 2 about $0.10, including the
load balancer, the second batch node during `pi-indexed` and the volumes).
The real risk to the bill is a forgotten cluster or an orphaned volume; `demo down` and
`demo verify` cover both.

## Deviations from the spec

- **Two read-only identities instead of one.** RBAC has no deny rule, so one identity cannot
  both read cluster-wide and be kept out of `restricted`. `kubescryer-readonly` binds the read
  role (everything except Secrets, listed explicitly instead of `*`) with a ClusterRoleBinding, so
  `get pods -A` works and `restricted` is readable. `kubescryer-scoped` binds the same role with
  RoleBindings in shop, data, batch, platform, chaos, default and kube-system only, so `restricted`
  and `get pods -A` are forbidden. Both get a cluster-scoped role (nodes, namespaces, PVs, storage,
  priority and ingress classes, APIServices, CRDs, node metrics) cluster-wide.
- **Cluster-level objects are YAML, not native Terraform resources.** Namespaces, quotas, the
  LimitRange, PriorityClass, RBAC and NetworkPolicies live in `k8s/_cluster/` and the platform
  stack applies them with `kubernetes_manifest` (the spec's file names are kept), so the same
  files work on kind. Only the read-only token Secret is a native resource, so the apply can wait
  for the token.
- **`do-block-storage-retain` is not created**: DOKS ships it (Retain, `dobs.csi.digitalocean.com`),
  and creating it would conflict. kind gets one from `k8s/_kind/`.
- **Helm-installed images are pinned by chart version, not digest** (Online Boutique 0.10.7,
  podinfo 7.0.0, ingress-nginx 4.15.1, metrics-server 3.14.0, kube-prometheus-stack 96.3.0,
  fluent-bit 0.59.0). Every image in
  `k8s/` is pinned by digest.
- **Online Boutique values**: `frontend.externalService = false` (the default would create a
  second billable load balancer); `loadGenerator.checkFrontendInitContainer = false` (its
  initContainer sets no requests, which shop's ResourceQuota rejects); `emailservice` and
  `recommendationservice` CPU limits raised from 200m to 1 (on DOKS the two Python services sat at
  their limit, 73% of periods throttled, and crash-looped on their 1 s gRPC probes). The first
  workloads apply hit Helm's 15 minute timeout because of that, and the half-installed release had
  to be imported into state.
- **podinfo requests 50m CPU** (chart default 1m, first try 10m): idle podinfo uses about 6m, so
  with a small request its HPA sat at 5 replicas with no load.
- **`traffic-burst` uses 16 busybox `wget` loops instead of `hey`**, to stay on one pinned image.
- **`stuck-rollout` is driven by an in-cluster Job** (kubectl image, a Role scoped to that one
  Deployment) that waits for v1 and then sets the v2 image. That keeps it a plain-YAML fixture for
  kind and Terraform alike, without a local `kubectl` step against the cluster.
- **`flaky` probes `/`, not `/healthz`**: podinfo's random delay and errors skip `/healthz`.
- **`quota-blocked` requests 3500m** and the batch LimitRange allows up to 4 CPU, so the quota,
  not the LimitRange, is what rejects it.
- **Only `pi-indexed` and `pg-backup` target the batch pool.** The other batch Jobs have no node
  selector and run on the workers.
- **Not exercised**: the Retain PV showing as Released (the workloads destroy deletes the claim
  and the cluster destroy follows within a minute, so it was never observed), scaling `valkey` to 4 to see the Pending pod (it would drift from the YAML),
  turning `enable_chaos` and `enable_metrics_server` off, and re-validating spike 4 against this
  cluster.
- **ingress-nginx**: as far as I know the upstream project announced its retirement (best-effort
  maintenance ending in 2026); I did not re-check its status for this build. Chart 4.15.1 works
  and is fine for a disposable demo, but check before relying on it longer term.


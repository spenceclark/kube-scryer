# Kube Scryer demo cluster spec

Dec 15, 2026 @Spencer Clark

## Summary

Run a small, disposable DOKS cluster named `scryer-demo` with about a dozen workloads across five namespaces, created and destroyed by one Terraform root. The workloads are chosen so that every resource kind KubeScryer should understand appears at least once, and so that a handful of them misbehave on purpose: crash loops, OOM kills, pending pods, failing Jobs, services with no endpoints and an HPA that keeps scaling.

- **Target:** DigitalOcean Kubernetes (DOKS), region `ams3`, three worker nodes. It is a separate cluster from the existing `do-ams3-tally` context, which Terraform never touches.
- **Approach:** Terraform owns only the cluster, its node pools, the load balancer and DNS. Everything inside the cluster is Helm charts and plain manifests, applied by Terraform's Helm and Kubernetes providers in a second stage, so `terraform destroy` removes the lot.
- **Lifetime:** spin up for a demo or test session, tear down afterwards. DOKS bills hourly, so a cluster that lives a few hours a week costs a few dollars.
- **Fit with the design doc:** the spikes stay on kind/k3d with fixtures and no paid infrastructure. This cluster is the realistic, noisy environment for demos and for the first integrated MVP, not a spike dependency. The same manifests can also be applied to a local kind cluster for a free run.

## Coverage matrix

Every resource kind below appears in at least one healthy and, where it makes sense, one broken form. Names refer to the workloads in the next two sections.

| Kind | Healthy example | Broken or interesting example |
| --- | --- | --- |
| Namespace | `shop`, `data`, `batch`, `platform`, `chaos`, `restricted` | `restricted` is forbidden to the read-only identity |
| Deployment / ReplicaSet | Online Boutique (11 services), `podinfo`, `uploads` | `crashloop`, `stuck-rollout` (old and new ReplicaSets side by side) |
| StatefulSet | `postgres` (1 replica), `valkey` (3 replicas) | `valkey` pod on the tainted pool stays Pending if scaled to 4 |
| DaemonSet | `fluent-bit`, `node-probe`; DOKS's own `cilium`, `csi-do-node`, `do-node-agent` | `node-probe-batch` tolerates the batch taint, `fluent-bit` does not, so counts differ per pool |
| Job | `db-migrate` (one-off), `pi-indexed` (parallel, indexed completions) | `flaky-job` hits its `backoffLimit` and fails |
| CronJob | `pg-backup` every 15 min, `report` every 5 min, `traffic-burst` every 10 min | `failing-cron` fails every run; `suspended-cron` is suspended |
| Pod states | Running, Completed | CrashLoopBackOff, OOMKilled, ImagePullBackOff, Pending, CreateContainerConfigError, not Ready |
| ConfigMap | app config for `podinfo`, `report`, Online Boutique | `missing-config` references a key that does not exist |
| Secret | `postgres-credentials`, `valkey-auth` (dummy values) | `missing-secret` references a Secret that does not exist |
| StorageClass | `do-block-storage` (DOKS default), `do-block-storage-retain` | `pvc-pending` asks for a class that does not exist |
| PV / PVC | volumeClaimTemplates for `postgres` and `valkey`; standalone PVCs `uploads-data`, `backups` | `pvc-pending` stays Pending; a Retain-class PV survives its PVC and shows as Released |
| Service | ClusterIP (most apps), headless (`valkey`, `postgres`), LoadBalancer (`ingress-nginx`) | `orphan-svc` selects nothing; `never-ready` has endpoints that are never ready |
| EndpointSlice | created for every Service | empty for `orphan-svc`, all not-ready for `never-ready` |
| Ingress / IngressClass | `nginx` class; `shop` and `podinfo` hosts on nip.io | `dead-ingress` routes to a Service that does not exist |
| HorizontalPodAutoscaler | `frontend` (CPU, Online Boutique) | `podinfo-hpa` swings with bursts; `pinned-hpa` sits at `maxReplicas` |
| PodDisruptionBudget | `valkey` (minAvailable 2) | `strict-pdb` allows zero disruptions |
| ResourceQuota / LimitRange | quotas on `shop` and `batch`; LimitRange defaults in `batch` | `quota-blocked` cannot create pods (FailedCreate events) |
| Node / node pool | `workers` pool, `batch` pool with taint and labels | autoscaled `batch` pool adds a node during job bursts |
| ServiceAccount / RBAC | `kubescryer-readonly` ClusterRole with no Secret access | access to `restricted` and to Secrets is denied |
| NetworkPolicy | default-deny in `data`, allow from `shop` and `batch` | none deliberately broken |
| PriorityClass | `demo-critical` for `postgres` | `best-effort` pods with no requests or limits (QoS BestEffort) |
| Events | normal scheduling, scaling and job events | BackOff, FailedScheduling, Unhealthy, FailedCreate, ProgressDeadlineExceeded |
| Metrics API | metrics-server for `kubectl top` and the HPAs | can be disabled with one variable to test "metrics unavailable" |

Custom resources are left out of the core set on purpose. The optional Prometheus add-on (kube-prometheus-stack, `enable_prometheus`, on by default since 16 December 2026) adds the `monitoring.coreos.com` CRDs such as `ServiceMonitor`.

## Healthy workloads

The healthy set is one realistic microservice app, two stateful stores, a batch tier and the node-level agents. All images are public and pinned by digest in the build. Bitnami charts and images are avoided because their free catalogue was cut back in 2025; plain manifests use upstream images instead.

| Namespace | Workload | Kinds it brings | Why it is there |
| --- | --- | --- | --- |
| `shop` | [Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo): 11 services, `redis-cart` and the built-in `loadgenerator` | Deployments, ClusterIP Services, Ingress, HPA on `frontend`, ResourceQuota | Real call graph, steady traffic, varied requests and limits, many pods and images to inventory |
| `shop` | [podinfo](https://github.com/stefanprodan/podinfo) | Deployment, ConfigMap, Ingress, HPA | Tiny, well behaved, and the same image powers the fault workloads in `chaos` |
| `shop` | `uploads`: nginx serving files from a volume | Deployment, standalone PVC `uploads-data` (5 GiB, RWO) | A Deployment that owns storage, to contrast with StatefulSets |
| `data` | `postgres` (official `postgres:17` image) | StatefulSet, headless Service, volumeClaimTemplate (10 GiB), Secret, PriorityClass, NetworkPolicy | The classic stateful workload |
| `data` | `valkey` (3 replicas, official image) | StatefulSet, headless Service, 3 PVCs (1 GiB), PDB, Secret | Multi-replica StatefulSet with ordinal pods and a PDB |
| `batch` | `db-migrate` | Job (runs once at install, Completed) | Finished Job with history |
| `batch` | `pi-indexed` | Job, `completionMode: Indexed`, parallelism 3, completions 6 | Parallel Job across the tainted `batch` pool |
| `batch` | `pg-backup` | CronJob every 15 min, writes `pg_dump` to PVC `backups` on a Retain StorageClass | CronJob plus a PV that outlives its claim after teardown of the claim |
| `batch` | `report` | CronJob every 5 min, reads a ConfigMap, logs a summary | Frequent short Jobs and readable logs |
| `platform` | `ingress-nginx` (Helm) | Deployment, LoadBalancer Service, IngressClass | One DO load balancer for all Ingresses, hosts on `<ip>.nip.io` so no DNS is needed |
| `platform` | `metrics-server` (Helm, skipped if DOKS already serves `v1beta1.metrics.k8s.io`) | Deployment, APIService | Current CPU and memory for HPAs and allocation questions |
| `platform` | `fluent-bit` (Helm, stdout output only) | DaemonSet on the `workers` pool | Node agent; no log backend to pay for |
| `platform` | `node-probe` (busybox) | DaemonSet with a toleration for the batch taint | A DaemonSet that covers every node, to compare with `fluent-bit` |
| `platform` | `kubescryer-readonly` | ServiceAccount, ClusterRole, ClusterRoleBinding, token Secret | The least-privilege identity the design doc asks for: list and watch everything except Secrets, nothing in `restricted` |
| `restricted` | `vault-ish`: one idle pod | Namespace, Deployment | Target for "forbidden namespace" negative tests |

Kubernetes Events are only kept for about an hour, so the cluster should run for 30 to 60 minutes before a demo. That gives restart counts, completed and failed Jobs, HPA history and a full event timeline.

## Misbehaving workloads

All deliberate faults live in the `chaos` namespace, except the HPA and quota cases, so they can be switched off as a group with one Terraform variable (`enable_chaos = false`). Each one maps to a question from the design doc's example list.

| Workload | How it breaks | Signal KubeScryer should surface | Example question |
| --- | --- | --- | --- |
| `crashloop` | Container exits 1 after 20 s | CrashLoopBackOff, restart count climbing, BackOff events | Which pods have restarted most? |
| `oom-hog` | Limit 64 MiB, allocates 200 MiB | OOMKilled last state, restarts | Why does this pod keep dying? |
| `bad-image` | Tag that does not exist | ImagePullBackOff, ErrImagePull events | Show images and versions in this namespace |
| `unschedulable` | Requests 32 CPU | Pending forever, FailedScheduling events | Which pods are not running and why? |
| `never-ready` | Readiness probe on a path that returns 503 | Deployment 0/2 available, Service with no ready endpoints | Which services have no ready endpoints? |
| `orphan-svc` | Service selector matches no pods | Empty EndpointSlice | Which services have no ready endpoints? |
| `dead-ingress` | Ingress backend Service does not exist | Ingress pointing nowhere | Which Ingresses are broken? |
| `stuck-rollout` | v1 healthy, then v2 with a bad image; `maxUnavailable: 0` | Two ReplicaSets, ProgressDeadlineExceeded, old pods still serving | What happened to this deployment? |
| `missing-config` / `missing-secret` | References a ConfigMap key or Secret that does not exist | CreateContainerConfigError | Why won't this pod start? |
| `pvc-pending` | PVC asks for StorageClass `gold` | PVC Pending, its pod Pending | Which volumes are unbound? |
| `flaky` | podinfo with `--random-error` and `--random-delay`, liveness probe on the slow endpoint | Occasional restarts, Unhealthy events, noisy logs | Show recent errors for this app |
| `log-spammer` | Prints a mixed INFO/WARN/ERROR line every 200 ms | Large logs, useful for truncation and LogViewer tests | Show the last errors in this pod |
| `best-effort` | No requests or limits | QoS BestEffort, missing values in allocation charts | Compare requests and limits across namespaces |
| `failing-cron` (in `batch`) | Every run exits 1, `backoffLimit: 1` | Failed Jobs piling up | Which jobs failed today? |
| `flaky-job` (in `batch`) | Fails about half the time, `backoffLimit: 3` | Job with mixed failed and succeeded pods |  |
| `podinfo-hpa` (in `shop`) | `traffic-burst` CronJob runs `hey` against podinfo for 3 min every 10 min | HPA scales 1 to 5 and back, ScalingReplicaSet events | Show me how podinfo scaled |
| `pinned-hpa` (in `shop`) | `maxReplicas: 2`, target CPU 10%, steady load | HPA stuck at max, ScalingLimited condition | Which autoscalers are at their limit? |
| `quota-blocked` (in `batch`) | Requests more than the namespace ResourceQuota allows | ReplicaSet FailedCreate events, 0 pods | Why does this deployment have no pods? |
| `strict-pdb` | PDB with `maxUnavailable: 0` | Blocks node drains | Which PDBs would block maintenance? |

Two rules keep the faults from hurting the rest of the cluster. Every fault pod has small CPU and memory limits, and Terraform and Helm apply them with waiting turned off (`wait = false`, `wait_for_rollout = false`), so a broken workload never fails or hangs an apply.

## Cluster sizing and DOKS settings

Two node pools: three general workers and one tainted batch node that autoscales to two. Requests are estimated, not measured: roughly 1.5 vCPU and 1.5 GiB for Online Boutique, under 1 vCPU and 1.5 GiB for everything else, which leaves room for HPA scale-ups. Measure with `kubectl describe nodes` after the first install and resize if needed.

| Setting | Value | Reason |
| --- | --- | --- |
| Cluster name | `scryer-demo` | kubeconfig context becomes `do-ams3-scryer-demo`, clearly distinct from `do-ams3-tally` |
| Region | `ams3` | Same as the earlier Tally experiment and its Spaces state bucket |
| Kubernetes version | exact slug, e.g. `1.37.2-do.1` (check `doctl kubernetes options versions`) | A floating version would turn an unchanged apply into an upgrade |
| `ha` | `false`, set explicitly | The provider defaults HA to true from 1.36, which adds $40/month |
| `auto_upgrade` / `surge_upgrade` | `false` / `false` | Upgrades only through Terraform; `strict-pdb` would block a surge upgrade anyway |
| `destroy_all_associated_resources` | `true` | Deletes the load balancer and volumes Kubernetes created, so nothing billable survives a destroy |
| Pool `workers` | 3 x `s-2vcpu-4gb`, label `pool=workers` | 6 vCPU and 12 GiB raw; enough for all apps with headroom |
| Pool `batch` | `s-2vcpu-2gb`, autoscale 1 to 2, taint `workload=batch:NoSchedule`, label `pool=batch` | Gives taints, tolerations, a second pool and cluster-autoscaler events |
| Tags | `kubescryer`, `terraform`, `demo` | Lets the teardown check find leftovers with `doctl` |

A cheaper variant for quick checks drops the batch pool and runs 2 workers; a roomier one moves `workers` to `s-4vcpu-8gb`. Both are a one-line change in `terraform.tfvars`.

## Terraform layout

Three stacks with separate state, the same split that worked in the TerraFormTally experiment: the cluster, the platform add-ons, then the workloads. The DigitalOcean provider docs warn against creating a cluster and using the Kubernetes provider against it in the same configuration, so the split is required, not just tidy. Pinned versions follow TerraFormTally: Terraform `~> 1.17.3`, `digitalocean/digitalocean ~> 2.111`, `hashicorp/kubernetes ~> 3.6`, plus `hashicorp/helm` (current 3.x, to be pinned in the build).

```text
E:\Code\KubeScryer\infra\demo-cluster\
  README.md
  terraform.tfvars.example     region, version slug, pool sizes, enable_chaos, enable_metrics_server
  cluster\                     digitalocean provider only
    main.tf                    digitalocean_kubernetes_cluster (workers pool), ha = false
    batch_pool.tf              digitalocean_kubernetes_node_pool "batch" (taint, autoscale 1-2)
    outputs.tf                 cluster name, id, version; no kubeconfig output
  platform\                    kubernetes + helm providers, credentials from the cluster data source
    namespaces.tf              shop, data, batch, platform, chaos, restricted; quotas, LimitRanges
    storage.tf                 do-block-storage-retain StorageClass, demo-critical PriorityClass
    rbac.tf                    kubescryer-readonly ServiceAccount, ClusterRole, binding, token
    network.tf                 NetworkPolicies for data
    addons.tf                  helm_release: ingress-nginx, metrics-server (toggle), fluent-bit
    outputs.tf                 ingress IP, path of the generated read-only kubeconfig
  workloads\                   kubernetes + helm providers
    apps.tf                    helm_release: online-boutique, podinfo
    manifests.tf               kubernetes_manifest for_each over k8s\*\*.yaml (manifest_decode_multi)
    chaos.tf                   same, gated by var.enable_chaos, waits disabled
  k8s\                         plain YAML, one folder per app; also works with kubectl apply on kind
    data\postgres  data\valkey  batch\...  chaos\crashloop  chaos\oom-hog  ...
  scripts\
    demo.py                    uv run demo up | down | status | verify (Windows friendly)
```

**State.** Reuse the existing private, versioned Spaces bucket `tally-terraform-state` in `ams3` with new keys (`kubescryer-demo/cluster`, `/platform`, `/workloads`) and `use_lockfile = true`. It already exists and is paid for, so this adds no cost.

**Credentials.** `DIGITALOCEAN_TOKEN` from the system environment for the DigitalOcean provider and `doctl`; the Spaces key pair as `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` for the backend. The Kubernetes and Helm providers read the cluster's endpoint, CA and token from the `digitalocean_kubernetes_cluster` data source, never from the current kubeconfig context, so the stacks cannot touch `do-ams3-tally` by accident. Demo Secrets hold generated dummy values only.

**Spin up** (`uv run demo up`, about 15 minutes):

1. `terraform -chdir=cluster apply` (about 8 minutes, going by the Tally run).
2. `doctl kubernetes cluster kubeconfig save scryer-demo` for Spencer's own `kubectl` and Lens.
3. `terraform -chdir=platform apply`, which waits for the ingress load balancer IP.
4. `terraform -chdir=workloads apply`.
5. Print the nip.io URLs and the path to `scryer-readonly.kubeconfig`, which KubeScryer should use instead of the admin context.

**Tear down** (`uv run demo down`, about 5 minutes):

1. `terraform destroy` in reverse order: workloads, platform, cluster. A `--fast` flag skips straight to the cluster destroy and then empties the two upper states, since `destroy_all_associated_resources` already removed everything they managed.
2. Remove the `do-ams3-scryer-demo` context from the local kubeconfig.
3. Verify with `doctl` that no clusters, droplets, volumes, load balancers or snapshots tagged `kubescryer` remain, and save the output under `infra/demo-cluster/evidence/`, as TerraFormTally did. The Retain-class backup volume is the one most likely to be left behind, so the check lists unattached volumes explicitly.

## Monthly cost

The recommended cluster costs about $0.16 an hour, which is about $104 a month if left running all the time and about $6 a month at 40 hours of use. The control plane is free with `ha = false`, and DOKS bills nodes per second with a 672-hour monthly cap. Prices are DigitalOcean list prices in USD, checked on 15 December 2026.

| Item | Quantity | $/hour | $/month always on |
| --- | --- | --- | --- |
| Worker nodes `s-2vcpu-4gb` | 3 | 0.107 | 72.00 |
| Batch node `s-2vcpu-2gb` | 1 (2 at peak adds $0.027/h) | 0.027 | 18.00 |
| Load balancer (ingress-nginx) | 1 | 0.018 | 12.00 |
| Block storage volumes | 23 GiB (postgres 10, valkey 3, uploads 5, backups 5) | 0.003 | 2.30 |
| Control plane, bandwidth (2,000 GiB per node included), DNS |  | 0 | 0 |
| **Total** |  | **0.155** | **104.30** |

Other shapes: the lean variant (2 workers, no batch pool) is about $62 a month always on or $0.09 an hour; the roomy variant (3 x `s-4vcpu-8gb`) is about $176 a month. Turning on the HA control plane would add $40 a month, and the Spaces state bucket's existing $5 a month is shared with TerraFormTally. The real risk to the bill is a forgotten cluster or an orphaned volume, which the teardown check covers.

Sources: [DOKS pricing](https://docs.digitalocean.com/products/kubernetes/details/pricing), [Kubernetes pricing page](https://www.digitalocean.com/pricing/kubernetes), [Droplet pricing](https://www.digitalocean.com/pricing/droplets), [Volume pricing](https://www.digitalocean.com/pricing/volumes), [Load balancer pricing](https://www.digitalocean.com/pricing/load-balancers), [Terraform `digitalocean_kubernetes_cluster`](https://docs.digitalocean.com/reference/terraform/reference/resources/kubernetes_cluster).

## Risks and open questions

- **Real data leaves the machine.** Anything KubeScryer reads from this cluster goes to the model provider. The demo cluster holds only synthetic data and dummy Secrets, which is the point of building it.
- **Apply hangs on broken workloads.** Mitigated by `wait = false` on every chaos resource; the build should test that a full `apply` finishes with all faults enabled.
- **Orphaned billable resources.** `destroy_all_associated_resources` plus the `doctl` verification step. The Retain-class volume is the one to watch.
- **Event history is short.** Events expire after about an hour, so demos need the warm-up period, or a later optional event exporter.
- **Requests are estimates.** Online Boutique's actual footprint should be measured after the first install before settling on node sizes.

Decisions (15 December 2026):

- State goes in the existing `tally-terraform-state` Spaces bucket under `kubescryer-demo/` keys; no local-state fallback.
- The `k8s/` fixtures double as spike 4's kind fixtures, so one set of manifests serves both, and spike 4 is validated again on this cluster once it is built.
- kube-prometheus-stack stayed out of the first build. Added on 16 December 2026 as a Helm release in the platform stack instead of a separate module: Prometheus, its operator and kube-state-metrics only, with storage in an emptyDir.

Next step is the build task: write the three stacks and the `k8s/` folder, run one full up and down cycle, and record the evidence and the measured requests.

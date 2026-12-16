#!/usr/bin/env bash
# A free local cluster with the demo fixtures (healthy and deliberately broken workloads), plus
# kubeconfigs for the two read-only identities. Writes only to dev/.local; ~/.kube is never touched.
# KIND overrides the kind binary.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$here/.local"
k8s="$here/../infra/demo-cluster/k8s"
kind="${KIND:-$here/../spikes/04-k8s-mcp/bin/kind.exe}"
mkdir -p "$out"
admin="$out/admin.kubeconfig"
k() { kubectl --kubeconfig "$admin" --context kind-kubescryer-dev "$@"; }

cat > "$out/kind.yaml" <<'YAML'
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
  - role: worker
    labels: {pool: workers}
  - role: worker
    labels: {pool: batch}
YAML
# Kubernetes 1.35+ refuses cgroup v1, which Docker Desktop may still use, so pin 1.34.
image='kindest/node:v1.34.11@sha256:44e222ee2132dab25ff87301682f89eb82c7880ea3a1bf543bfe9708fd08d67d'
"$kind" create cluster --name kubescryer-dev --config "$out/kind.yaml" --kubeconfig "$admin" --image "$image" --wait 180s
k taint node kubescryer-dev-worker2 workload=batch:NoSchedule
k apply -f "$k8s/_cluster/namespaces.yaml"
k apply -f "$k8s/_cluster/" -f "$k8s/_kind/"
k apply -R -f "$k8s/shop" -f "$k8s/data" -f "$k8s/batch" -f "$k8s/platform" -f "$k8s/restricted" -f "$k8s/chaos"
# Current usage. kind's kubelets use self-signed certificates, hence the extra flag.
k apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.8.0/components.yaml
k -n kube-system patch deployment metrics-server --type=json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
# Usage history, with the same settings as the demo cluster. PROMETHEUS=0 leaves it out: it needs
# Helm and about 400 MB of memory.
extension=''
if [ "${PROMETHEUS:-1}" = 1 ]; then
  helm --kubeconfig "$admin" --kube-context kind-kubescryer-dev upgrade --install prometheus \
    kube-prometheus-stack --repo https://prometheus-community.github.io/helm-charts \
    --version 96.3.0 -n platform -f "$k8s/_helm/prometheus.yaml"
  extension='extensions: [{name: kubescryer, extension: {prometheus: "platform/prometheus-operated:9090"}}]'
fi

server=$(k config view --minify -o jsonpath='{.clusters[0].cluster.server}')
ca=$(k config view --minify --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
umask 077
for identity in readonly scoped admin; do
  file=$identity
  if [ "$identity" = admin ]; then file=full-access; fi # admin.kubeconfig is kind's own
  k -n platform wait --for=jsonpath='{.data.token}' "secret/kubescryer-$identity-token" --timeout=60s
  token=$(k -n platform get secret "kubescryer-$identity-token" -o jsonpath='{.data.token}' | base64 -d)
  # The default namespace is what makes the MCP server's all-namespace lists silently partial.
  cat > "$out/$file.kubeconfig" <<KC
apiVersion: v1
kind: Config
clusters:
- name: kind
  cluster: {server: "$server", certificate-authority-data: "$ca"}
users:
- name: kubescryer-$identity
  user: {token: "$token"}
contexts:
- name: kind-$identity
  context:
    cluster: kind
    user: kubescryer-$identity
    namespace: shop
    $extension
current-context: kind-$identity
KC
done
echo "Cluster up. Register with:"
echo "  uv run kubescryer clusters add ../dev/.local/readonly.kubeconfig"
echo "  uv run kubescryer clusters add ../dev/.local/scoped.kubeconfig"
echo "  uv run kubescryer clusters add ../dev/.local/full-access.kubeconfig"

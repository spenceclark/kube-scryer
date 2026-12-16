#!/usr/bin/env bash
# A free local cluster with the spike's fixtures, and KubeScryer's own read-only identity.
# Writes only to .local (git-ignored); ~/.kube is never touched. KIND overrides the kind binary.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
repo="$here/../.."
out="$here/.local"
kind="${KIND:-$repo/spikes/04-k8s-mcp/bin/kind.exe}"
context=kind-kubescryer-spike6
mkdir -p "$out"
admin="$out/admin.kubeconfig"
k() { kubectl --kubeconfig "$admin" --context "$context" "$@"; }
make() { uv run --project "$repo/server" python "$here/cluster/manifests.py" "$1"; }

cat > "$out/kind.yaml" <<'YAML'
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes: [{role: control-plane}, {role: worker}]
YAML
# Kubernetes 1.35+ refuses cgroup v1, which Docker Desktop may still use, so pin 1.34.
image='kindest/node:v1.34.11@sha256:44e222ee2132dab25ff87301682f89eb82c7880ea3a1bf543bfe9708fd08d67d'
"$kind" create cluster --name kubescryer-spike6 --config "$out/kind.yaml" --kubeconfig "$admin" --image "$image" --wait 180s
k taint node kubescryer-spike6-control-plane node-role.kubernetes.io/control-plane:NoSchedule- || true
(cd "$out" && uv run --project "$repo/server" kubescryer identity create --kubeconfig "$admin" --context "$context" --yes)
make types | k apply -f -
k wait --for=condition=Established crd --all --timeout=60s
make objects | k apply -f -
echo "Cluster up. The crashing containers need about a minute and a half to settle."

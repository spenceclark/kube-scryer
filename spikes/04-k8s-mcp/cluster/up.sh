#!/usr/bin/env bash
# Recreate the spike 4 cluster: kind + fixtures + read-only identity. Never touches ~/.kube/config.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
kind="$here/../bin/kind.exe"
# Kubernetes 1.35+ refuses cgroup v1; Docker Desktop's WSL2 kernel here is cgroup v1, so pin 1.34.
image='kindest/node:v1.34.11@sha256:44e222ee2132dab25ff87301682f89eb82c7880ea3a1bf543bfe9708fd08d67d'
"$kind" create cluster --name kubescryer --kubeconfig "$here/admin.kubeconfig" --image "$image" --wait 180s
"$here/k.sh" apply -f "$here/fixtures.yaml" -f "$here/reader-rbac.yaml"
"$here/k.sh" -n kubescryer wait --for=jsonpath='{.data.token}' secret/reader-token --timeout=60s
token=$("$here/k.sh" -n kubescryer get secret reader-token -o jsonpath='{.data.token}' | base64 -d)
server=$("$here/k.sh" config view --minify -o jsonpath='{.clusters[0].cluster.server}')
ca=$("$here/k.sh" config view --minify --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
umask 077
cat > "$here/reader.kubeconfig" <<KC
apiVersion: v1
kind: Config
clusters:
- name: kind-kubescryer
  cluster: {server: "$server", certificate-authority-data: "$ca"}
users:
- name: kubescryer-reader
  user: {token: "$token"}
contexts:
- name: kind-kubescryer-reader
  context: {cluster: kind-kubescryer, user: kubescryer-reader}
current-context: kind-kubescryer-reader
KC
echo "cluster up; reader.kubeconfig written"

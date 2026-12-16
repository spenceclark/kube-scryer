#!/usr/bin/env bash
# Delete the spike's cluster and its kubeconfigs.
here="$(cd "$(dirname "$0")/.." && pwd)"
kind="${KIND:-$here/../04-k8s-mcp/bin/kind.exe}"
"$kind" delete cluster --name kubescryer-spike6 --kubeconfig "$here/.local/admin.kubeconfig"
rm -rf "$here/.local"

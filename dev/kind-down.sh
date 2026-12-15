#!/usr/bin/env bash
# Delete the local test cluster and its kubeconfigs.
here="$(cd "$(dirname "$0")" && pwd)"
kind="${KIND:-$here/../spikes/04-k8s-mcp/bin/kind.exe}"
"$kind" delete cluster --name kubescryer-dev --kubeconfig "$here/.local/admin.kubeconfig"
rm -rf "$here/.local"

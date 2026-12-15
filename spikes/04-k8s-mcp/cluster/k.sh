#!/usr/bin/env bash
# kubectl pinned to the disposable kind cluster. Never call bare kubectl in this spike.
here="$(cd "$(dirname "$0")" && pwd)"
exec kubectl --kubeconfig "$here/admin.kubeconfig" --context kind-kubescryer "$@"

#!/usr/bin/env bash
here="$(cd "$(dirname "$0")" && pwd)"
"$here/../bin/kind.exe" delete cluster --name kubescryer --kubeconfig "$here/admin.kubeconfig"
rm -f "$here/admin.kubeconfig" "$here/reader.kubeconfig"

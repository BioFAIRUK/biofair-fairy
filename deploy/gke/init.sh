#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 2 ]]; then
  echo "Usage: $0 [kubectl-context] [namespace]" >&2
  exit 2
fi

context="${1:-$(kubectl config current-context)}"
namespace="${2:-default}"
manifest_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
kube=(kubectl --context "$context" --namespace "$namespace")
manifests=(-f "$manifest_dir/fairy-mcp.yaml" -f "$manifest_dir/litellm.yaml")

# Check both manifests before changing the namespace, including immutable fields.
"${kube[@]}" apply --dry-run=server "${manifests[@]}"

secret_state=$("${kube[@]}" get secret litellm-secrets --ignore-not-found \
  -o 'go-template={{if index .data "LITELLM_MASTER_KEY"}}ready{{else}}missing-key{{end}}')
if [[ $secret_state == missing-key ]]; then
  echo "Add LITELLM_MASTER_KEY to the existing litellm-secrets Secret in namespace $namespace." >&2
  exit 1
fi

if [[ -z $secret_state ]]; then
  master_key_hex=$(openssl rand -hex 32)
  printf 'LITELLM_MASTER_KEY=sk-%s\n' "$master_key_hex" |
    "${kube[@]}" create secret generic litellm-secrets --from-env-file=/dev/stdin
  unset master_key_hex
fi

"${kube[@]}" apply "${manifests[@]}"
"${kube[@]}" rollout status statefulset/fairy-mcp --timeout=5m
"${kube[@]}" rollout status statefulset/litellm --timeout=5m
"${kube[@]}" get service litellm-lb

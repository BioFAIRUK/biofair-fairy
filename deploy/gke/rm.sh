#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 2 ]]; then
  echo "Usage: $0 [kubectl-context] [namespace]" >&2
  exit 2
fi

context="${1:-$(kubectl config current-context)}"
namespace="${2:-default}"
manifest_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

kubectl --context "$context" --namespace "$namespace" delete --ignore-not-found \
  -f "$manifest_dir/litellm.yaml" \
  -f "$manifest_dir/fairy-mcp.yaml"

#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 2 ]]; then
  echo "Usage: $0 [kubectl-context] [namespace]" >&2
  exit 2
fi

context="${1:-$(kubectl config current-context)}"
namespace="${2:-default}"
kube=(kubectl --context "$context" --namespace "$namespace")

fairy_ips=$("${kube[@]}" get endpointslices -l kubernetes.io/service-name=fairy-mcp \
  -o 'jsonpath={range .items[*].endpoints[?(@.conditions.ready==true)]}{.addresses[*]}{" "}{end}')
if [[ -z $fairy_ips ]]; then
  echo "The fairy-mcp Service has no ready endpoints in namespace $namespace." >&2
  exit 1
fi

probe_fairy() {
  "${kube[@]}" exec -i "$1" -- python - "$2" "$fairy_ips" <<'PY'
import socket
import sys

expect_allowed = sys.argv[1] == "allow"
service_addresses = socket.getaddrinfo("fairy-mcp", 8000, type=socket.SOCK_STREAM)
targets = {address[4][0] for address in service_addresses}
targets.update(sys.argv[2].split())

for host in sorted(targets):
    try:
        with socket.create_connection((host, 8000), timeout=3):
            pass
    except (TimeoutError, ConnectionRefusedError) as error:
        if expect_allowed:
            raise SystemExit(f"LiteLLM could not reach FAIRy at {host}:8000: {error}")
    else:
        if not expect_allowed:
            raise SystemExit(f"The test pod unexpectedly connected to FAIRy at {host}:8000.")
PY
}

probe_fairy statefulset/litellm allow

"${kube[@]}" exec -i statefulset/litellm -c litellm -- python - <<'PY'
import asyncio
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client


async def check_mcp():
    key = os.environ["LITELLM_MASTER_KEY"]
    headers = {"x-litellm-api-key": f"Bearer {key}"}
    async with create_mcp_http_client(headers=headers) as http_client:
        async with streamable_http_client(
            "http://127.0.0.1:4000/fairy/mcp", http_client=http_client
        ) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                tool_names = {tool.name for tool in (await session.list_tools()).tools}
                ping = next((name for name in ("fairy-ping", "fairy_ping", "ping") if name in tool_names), None)
                if ping is None:
                    raise RuntimeError("LiteLLM did not list the FAIRy ping tool.")
                result = await session.call_tool(ping, arguments={})
                if result.model_dump(by_alias=True).get("isError") or not any(
                    item.type == "text" and item.text == "pong" for item in result.content
                ):
                    raise RuntimeError("The FAIRy ping tool did not return pong through LiteLLM.")
                print(f"LiteLLM listed {len(tool_names)} FAIRy tools and {ping} returned pong.")


async def main():
    await asyncio.wait_for(check_mcp(), timeout=30)


asyncio.run(main())
PY

image=$("${kube[@]}" get statefulset litellm \
  -o 'jsonpath={.spec.template.spec.containers[?(@.name=="litellm")].image}')
test_pod=$("${kube[@]}" run "fairy-mcp-test-$$-$RANDOM" --image="$image" --restart=Never \
  --labels=app.kubernetes.io/name=fairy-mcp-test \
  --overrides='{"spec":{"automountServiceAccountToken":false,"activeDeadlineSeconds":180}}' \
  -o name --command -- python -c 'import time; time.sleep(180)')

trap '"${kube[@]}" delete "$test_pod" --ignore-not-found --timeout=30s || exit 1' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"${kube[@]}" wait --for=condition=Ready "$test_pod" --timeout=90s
probe_fairy "$test_pod" deny
echo "Direct connections to the FAIRy Service and ready pod IPs were blocked from the test pod."

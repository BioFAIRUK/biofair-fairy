# biofair-fairy
AI agent and MCP tools for Data Commons

## Run FAIRy in Docker

The image contains the FAIRy MCP server and the skills under `fairy/skills/`.

```sh
docker build -t fairy-mcp .
docker run --rm -p 127.0.0.1:8000:8000 fairy-mcp
```

Connect a Streamable HTTP MCP client to `http://127.0.0.1:8000/mcp`.

## Publish to GitHub Container Registry

The [GitHub Actions workflow](.github/workflows/publish-image.yml) builds the
image, calls `ping` over HTTP, and reads the bundled skills before pushing.
It runs on pushes to `main` and can be run manually from `main`. It publishes
`ghcr.io/biofairuk/biofair-fairy:COMMIT_SHA` using the workflow's built-in
`GITHUB_TOKEN` with `packages: write`.

New packages are private by default. To allow anonymous pulls, set the package
visibility to public. If the package already exists, give this repository write
access under the package's **Manage Actions access** settings.
[GitHub Container Registry documentation](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

## Deploy to GKE

The [GKE manifest](deploy/gke/fairy-mcp.yaml) runs one FAIRy replica and
exposes the unauthenticated Streamable HTTP endpoint at
`http://fairy.biofair.uk/mcp`. The single replica keeps requests for a
FastMCP session on the same process. The external LoadBalancer Service
forwards TCP port 80 to the MCP server on port 8000. The cluster needs an
`amd64` node and access to Docker Hub. HTTPS requires a component that
terminates TLS. [GKE LoadBalancer Services](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/service-load-balancer)

1. Apply the manifest to the target context and an existing namespace, then
   wait for the workload and Service address.

   ```sh
   kubectl --context "$GKE_CONTEXT" -n "$NAMESPACE" apply -f deploy/gke/fairy-mcp.yaml
   kubectl --context "$GKE_CONTEXT" -n "$NAMESPACE" rollout status statefulset/fairy-mcp --timeout=5m
   kubectl --context "$GKE_CONTEXT" -n "$NAMESPACE" get service fairy-mcp-lb --watch
   ```

2. Point the DNS A record for `fairy.biofair.uk` at the Service's
   `EXTERNAL-IP`. For an address that survives Service recreation, [configure
   a regional static IP](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/service-load-balancer-parameters#static-ip).
3. Connect a Streamable HTTP MCP client to `http://fairy.biofair.uk/mcp`
   and call `ping`.

If the Gateway variant is already deployed, the new `fairy-mcp-lb` Service
can be provisioned alongside it. After verifying the DNS cutover, retire the
old Gateway, HTTPRoute, HealthCheckPolicy, GCPBackendPolicy, and its
`fairy-mcp` ClusterIP Service.

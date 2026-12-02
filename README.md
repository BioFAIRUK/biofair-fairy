# biofair-fairy
AI agent and MCP tools for Data Commons

## Run FAIRy in Docker

The image contains the FAIRy MCP server and the skills under `fairy/skills/`.

```sh
docker build -t fairy-mcp .
docker run --rm -p 127.0.0.1:8000:8000 fairy-mcp
```

Connect a Streamable HTTP MCP client to `http://127.0.0.1:8000/mcp`.

## Publish to Docker Hub

The [GitHub Actions workflow](.github/workflows/publish-image.yml) builds the
image, calls `ping` over HTTP, and reads the bundled skills before pushing.
It runs on pushes to `main` and can be run manually from `main`. It publishes
`docker.io/NAMESPACE/fairy-mcp:COMMIT_SHA`.

1. Create or select the `fairy-mcp` repository in your Docker Hub account or
   organization. Give the publishing account write access and create a
   [Docker Hub personal access token](https://docs.docker.com/security/access-tokens/)
   with write permission.
2. In GitHub, open **Settings → Secrets and variables → Actions** and add
   these repository settings.

   | Name | Where | Value |
   | --- | --- | --- |
   | `DOCKERHUB_USERNAME` | Variables | Docker Hub username that owns the token |
   | `DOCKERHUB_TOKEN` | Secrets | Docker Hub access token |
   | `DOCKERHUB_NAMESPACE` | Variables | Optional Docker Hub repository owner. Defaults to `DOCKERHUB_USERNAME`. Set this to the organization name for an organization repository. |

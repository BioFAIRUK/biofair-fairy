# biofair-fairy
AI agent and MCP tools for Data Commons

## Run FAIRy in Docker

The image contains the FAIRy MCP server and the skills under `fairy/skills/`.

```sh
docker build -t fairy-mcp .
docker run --rm -p 127.0.0.1:8000:8000 fairy-mcp
```

Connect a Streamable HTTP MCP client to `http://127.0.0.1:8000/mcp`.

## Publish to Google Artifact Registry

The [GitHub Actions workflow](.github/workflows/publish-image.yml) builds the
image, calls `ping` over HTTP, and reads the bundled skills before pushing.
It runs on pushes to `main` and can be run manually from `main`. It publishes
`LOCATION-docker.pkg.dev/PROJECT_ID/REPOSITORY/fairy-mcp:COMMIT_SHA`.

1. Create a [standard Docker repository](https://docs.cloud.google.com/artifact-registry/docs/repositories/create-repos)
   in Artifact Registry or select an existing one. Grant a dedicated publisher
   service account `roles/artifactregistry.writer` on that repository.
2. [Configure Workload Identity Federation for GitHub Actions](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines).
   Restrict the provider to the numeric GitHub repository ID for
   `BioFAIRUK/biofair-fairy` and `assertion.ref == 'refs/heads/main'`. Map
   `attribute.repository_id=assertion.repository_id` alongside
   `google.subject=assertion.sub`, then grant `roles/iam.workloadIdentityUser`
   on the publisher service account to the pool's repository-specific principal
   set (`principalSet://iam.googleapis.com/projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/POOL_ID/attribute.repository_id/REPOSITORY_ID`).
3. Add these repository variables under **Settings → Secrets and variables →
   Actions → Variables**.

   | Variable | Value |
   | --- | --- |
   | `GAR_LOCATION` | Artifact Registry location, for example `europe-west2` |
   | `GAR_PROJECT_ID` | Google Cloud project ID that owns the Docker repository |
   | `GAR_REPOSITORY` | Docker repository name |
   | `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full provider resource name starting with `projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/` |
   | `GCP_SERVICE_ACCOUNT` | Publisher service account email |

The workflow requests a short-lived Google Cloud access token through GitHub OIDC.

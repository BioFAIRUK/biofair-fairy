FROM python:3.14-slim AS base

FROM base AS build
WORKDIR /build
COPY --from=ghcr.io/astral-sh/uv:0.10.0 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY fairy/ fairy/
RUN uv sync --locked --no-dev --no-editable --no-cache --no-python-downloads

FROM base
COPY --from=build /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    FAIRY_MCP_HOST=0.0.0.0
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "fairy.mcp.server"]

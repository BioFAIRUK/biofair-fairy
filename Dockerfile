FROM python:3.14-slim AS base

FROM base AS build
WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY fairy/ fairy/
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir . \
    && /opt/venv/bin/python -m pip check

FROM base
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    FAIRY_MCP_HOST=0.0.0.0
USER 10001:10001
RUN tesseract --list-langs | grep -Fx eng
EXPOSE 8000
CMD ["python", "-m", "fairy.mcp.server"]

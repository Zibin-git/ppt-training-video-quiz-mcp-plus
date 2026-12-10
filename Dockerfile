# syntax=docker/dockerfile:1
# MCP server over stdio. Run with: docker run -i --rm ...
# No port is exposed: the MCP protocol speaks over stdin/stdout.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PPTVS_ALLOWED_PATHS=/ppt

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        ffmpeg \
        fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY pptquiz/ ./pptquiz/
COPY examples/ ./examples/

# /app/storage holds uploads, task metadata and generated artifacts.
# Mount a host directory here to persist results across --rm containers.
# /ppt is the read-only mount point for PPT files supplied by the client.
RUN mkdir -p /app/storage/uploads /ppt

CMD ["python", "-m", "pptquiz.mcp_server"]

# syntax=docker/dockerfile:1
# MCP server over stdio. Run with: docker run -i --rm ...
# No port is exposed: the MCP protocol speaks over stdin/stdout.
FROM python:3.11-slim

ARG TARGETARCH

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PPTVS_ALLOWED_PATHS=/ppt

# Static ffmpeg instead of the apt build: the apt package drags in ~450MB of
# X11/GL/V4L libraries we never use in headless rendering.
# BtbN/FFmpeg-Builds GPL statics are used because the code needs the
# libass-based `subtitles` filter and drawtext (johnvansickle statics lack
# both). Only the ffmpeg binary is shipped — no code path uses ffprobe.
# TARGETARCH (amd64/arm64) maps to BtbN's linux64/linuxarm64 asset names.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates curl xz-utils fonts-noto-cjk fontconfig-config; \
    case "${TARGETARCH}" in \
      amd64) FFDIR="linux64" ;; \
      arm64) FFDIR="linuxarm64" ;; \
      *) echo "unsupported TARGETARCH=${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL \
      "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n8.1-latest-${FFDIR}-gpl-8.1.tar.xz" \
      -o /tmp/ffmpeg.tar.xz; \
    mkdir /tmp/ffx && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp/ffx --strip-components=1; \
    mv /tmp/ffx/bin/ffmpeg /usr/local/bin/ffmpeg; \
    chmod +x /usr/local/bin/ffmpeg; \
    rm -rf /tmp/ffmpeg.tar.xz /tmp/ffx; \
    apt-get purge -y curl xz-utils; \
    apt-get autoremove -y; \
    rm -rf /var/lib/apt/lists/*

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

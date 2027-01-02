# syntax=docker/dockerfile:1
# PolyArt Benchmark — single OCI-compliant image for Docker & Apple Container (linux/arm64 & linux/amd64)

FROM node:22-bookworm-slim AS node-runtime

FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.title="PolyArt Benchmark" \
      org.opencontainers.image.description="PolyArt Benchmark Mission Control, Gallery, and headless Chromium verification/filming runtime" \
      org.opencontainers.image.source="https://github.com/localarena/polyart-benchmark"

ARG INSTALL_PI_CLI=1
ARG EXTRA_NPM_PACKAGES=""

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    POLYART_CONTAINER=1 \
    POLYART_HOST=0.0.0.0 \
    POLYART_PORT=8765 \
    POLYART_NO_OPEN=1 \
    POLYART_NO_RELOAD=1 \
    PI_CODING_AGENT_DIR=/root/.pi/agent

# Copy Node.js 22 LTS + npm/npx from official Debian Bookworm image (multi-arch: arm64 & amd64)
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -sf ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# System runtime dependencies:
# - ffmpeg: MP4 showcase, highlight reel & comparison video encoding
# - fonts-dejavu-core / fonts-liberation: DejaVu Sans & Mono used by tools/sheet.py
# - openssl: automatic self-signed TLS certs for --https / --lan / WebXR sidecar
# - git, curl, ca-certificates: CLI agent tools and repo utilities
# - tini: clean PID 1 signal forwarding and zombie reaping for Chromium / agent subprocesses
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      curl \
      ffmpeg \
      fonts-dejavu-core \
      fonts-liberation \
      git \
      libatomic1 \
      openssl \
      tini \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python runtime dependencies and Playwright Chromium + OS shared libraries
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
 && python3 -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

# Optional coding-agent CLIs (Pi CLI enabled by default; set --build-arg INSTALL_PI_CLI=0 to skip,
# or pass e.g. --build-arg EXTRA_NPM_PACKAGES="@openai/codex @google/gemini-cli")
RUN if [ "$INSTALL_PI_CLI" = "1" ]; then \
      npm install -g @mariozechner/pi-coding-agent; \
    fi \
 && if [ -n "$EXTRA_NPM_PACKAGES" ]; then \
      npm install -g $EXTRA_NPM_PACKAGES; \
    fi \
 && npm cache clean --force

# Copy benchmark application source (runtime outputs excluded via .dockerignore)
COPY . /app

RUN mkdir -p /app/runs /app/comparisons /app/.captures /root/.pi/agent \
 && chmod +x /app/start.sh

# 8765: Mission Control & Gallery (HTTP)
# 8766: Automatic read-only HTTPS WebXR Gallery sidecar (optional)
EXPOSE 8765 8766

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS --max-time 3 "http://127.0.0.1:${POLYART_PORT:-8765}/api/state" >/dev/null 2>&1 || curl -fsSk --max-time 3 "https://127.0.0.1:${POLYART_PORT:-8765}/api/state" >/dev/null 2>&1

ENTRYPOINT ["tini", "--"]
CMD ["python3", "tools/arena.py"]

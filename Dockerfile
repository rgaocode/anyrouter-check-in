# ============================================================================
# AnyRouter Check-In — Docker Image
# ============================================================================
# Build:    docker compose build
# Run:      docker compose up -d
# Manual:   docker run --rm -it --env-file .env anyrouter-checkin python checkin.py
# ============================================================================

FROM python:3.11-slim

LABEL maintainer="AnyRouter Check-In"
LABEL description="AnyRouter multi-account auto check-in (Dockerized)"

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    CLOAKBROWSER_BINARY_PATH=/usr/bin/chromium \
    CLOAKBROWSER_AUTO_UPDATE=false

# ------------------------------------------------------------------
# System dependencies — use TUNA mirror (fast in China)
# ------------------------------------------------------------------
COPY <<'APT_SRC' /etc/apt/sources.list.d/debian.sources
Types: deb
URIs: http://mirrors.tuna.tsinghua.edu.cn/debian
Suites: trixie trixie-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp

Types: deb
URIs: http://mirrors.tuna.tsinghua.edu.cn/debian-security
Suites: trixie-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp
APT_SRC

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    chromium \
    fonts-liberation \
    libgbm1 \
    libgtk-3-0 \
    libxkbcommon0 \
    xdg-utils \
    && rm -rf /var/lib/apt/lists/*

# ------------------------------------------------------------------
# Application dependencies
# ------------------------------------------------------------------
WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir \
    "httpx[http2]>=0.24.0" \
    "cloakbrowser>=0.3.0" \
    "python-dotenv>=1.0.0" \
    && rm -rf /root/.cache/

# ------------------------------------------------------------------
# Copy application and entry point
# ------------------------------------------------------------------
COPY . .

# ------------------------------------------------------------------
# Runtime user (non-root) and directories
# ------------------------------------------------------------------
RUN groupadd -r appuser \
    && useradd -r -g appuser -d /app -s /bin/sh -c "App User" appuser \
    && chmod +x /app/docker-entrypoint.sh \
    && mkdir -p /app/checkin_data /app/browser_profiles /app/checkin_screenshots \
    && chown -R appuser:appuser /app

USER appuser

ENTRYPOINT ["/app/docker-entrypoint.sh"]
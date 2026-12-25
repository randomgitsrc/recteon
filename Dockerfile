# Multi-stage Dockerfile for Recteon (Frontend SPA + FastAPI Backend)
# Build: docker build -t recteon:latest .
# Run:   docker run -p 8080:8080 -v recteon-data:/data recteon:latest

# Stage 1: Build Vue 3 frontend assets natively on the build host ($BUILDPLATFORM)
# so multi-arch (amd64/arm64) releases avoid slow QEMU emulation for platform-independent static files.
FROM --platform=$BUILDPLATFORM node:22-alpine AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/ ./
RUN npx vite build

# Stage 2: Production Python 3.12 runtime
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RECTEON_STORAGE__DATA_DIR=/data \
    RECTEON_STORAGE__DB_PATH=/data/recteon.db \
    RECTEON_SERVER__HOST=0.0.0.0 \
    RECTEON_SERVER__PORT=8080

WORKDIR /app

# Pre-install locked third-party dependencies so source edits hit Docker layer cache
COPY backend/pyproject.toml backend/requirements.lock ./backend/
RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -c "import subprocess, sys, tomllib; deps = tomllib.load(open('./backend/pyproject.toml', 'rb'))['project']['dependencies']; subprocess.check_call([sys.executable, '-m', 'pip', 'install', '-c', './backend/requirements.lock', *deps])"

COPY llms.txt ./llms.txt
COPY backend/ ./backend/
COPY --from=frontend-builder /build/frontend/dist/ ./backend/recteon/static/

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-deps -c ./backend/requirements.lock ./backend \
    && useradd --system --uid 1000 --create-home recteon \
    && mkdir -p /data \
    && chown -R recteon:recteon /data /app

USER recteon

EXPOSE 8080

VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1

CMD ["recteon", "serve", "--host", "0.0.0.0", "--port", "8080"]

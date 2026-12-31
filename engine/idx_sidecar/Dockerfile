# syntax=docker/dockerfile:1
# ==============================================================================
# Auto-Signal Trading — Isolated IDX Sidecar Engine (`fzn0x/idx`)
# Runs strictly on internal Docker network (NO public host port).
# Zero coupling with Crypto screening / OB Radar workers.
# ==============================================================================
FROM python:3.12-slim

ARG IDX_VERSION=v0.8.6
ARG IDX_REPO=fzn0x/idx

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Jakarta \
    IDX_BIN=/usr/local/bin/idx \
    IDX_OUTPUT=json \
    IDX_CACHE_DIR=/app/idx_cache \
    IDX_CONFIG=/app/idx_config/config.toml \
    IDX_STOCKBIT_SESSION=/app/idx_config/stockbit-session.json \
    IDX_SIDECAR_DATA_DIR=/app/idx_sidecar_data \
    IDX_SIDECAR_HOST=0.0.0.0 \
    IDX_SIDECAR_PORT=8787

WORKDIR /app

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    tar \
    tzdata

# Download & SHA-256 verify prebuilt `fzn0x/idx` musl binary for target arch
RUN set -eu; \
    arch="$(uname -m)"; \
    case "$arch" in \
      x86_64|amd64) arch_part="x86_64" ;; \
      arm64|aarch64) arch_part="aarch64" ;; \
      *) echo "Unsupported arch: $arch" >&2; exit 1 ;; \
    esac; \
    version="${IDX_VERSION#v}"; \
    asset="idx-${version}-${arch_part}-unknown-linux-musl.tar.gz"; \
    base="https://github.com/${IDX_REPO}/releases/download/${IDX_VERSION}"; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --connect-timeout 20 --retry 3 -o "${tmp}/${asset}" "${base}/${asset}"; \
    curl -fsSL --connect-timeout 20 --retry 3 -o "${tmp}/SHA256SUMS" "${base}/SHA256SUMS"; \
    expected="$(grep " ${asset}\$" "${tmp}/SHA256SUMS" | awk '{print $1}')"; \
    actual="$(sha256sum "${tmp}/${asset}" | awk '{print $1}')"; \
    [ -n "$expected" ] && [ "$expected" = "$actual" ]; \
    tar -xzf "${tmp}/${asset}" -C "${tmp}"; \
    install -m 755 "${tmp}/idx-${version}-${arch_part}-unknown-linux-musl/idx" /usr/local/bin/idx; \
    rm -rf "${tmp}"; \
    /usr/local/bin/idx --version

COPY engine/requirements.txt /app/engine/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r /app/engine/requirements.txt

RUN mkdir -p /app/idx_cache /app/idx_config /app/idx_sidecar_data && chmod 700 /app/idx_config

COPY engine /app/engine

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=3)" || exit 1

CMD ["python", "-m", "engine.idx_sidecar.server"]

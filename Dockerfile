FROM debian:trixie-slim AS stockfish
ARG TARGETARCH
ARG STOCKFISH_RELEASE=latest
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "$TARGETARCH" in amd64) build=x86-64 ;; arm64) build=arm64 ;; *) echo "unsupported arch: $TARGETARCH" >&2; exit 1 ;; esac; \
    case "$STOCKFISH_RELEASE" in latest) base=releases/latest/download ;; *) base="releases/download/$STOCKFISH_RELEASE" ;; esac; \
    curl -fsSL "https://github.com/official-stockfish/Stockfish/$base/stockfish-linux-$build-universal.tar.gz" | tar -xz -C /tmp; \
    install -m 0755 "/tmp/stockfish/stockfish-linux-$build-universal" /usr/local/bin/stockfish

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY --from=stockfish /usr/local/bin/stockfish /usr/local/bin/stockfish
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    PYTHONUNBUFFERED=1 \
    MYSTICHESS_HOST=0.0.0.0 \
    MYSTICHESS_PORT=8765 \
    MYSTICHESS_DB=/data/mystichess.db \
    STOCKFISH_PATH=/usr/local/bin/stockfish
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY src ./src
RUN uv sync --frozen
RUN useradd --system --uid 10001 coach && mkdir /data && chown coach /data
USER coach
VOLUME /data
EXPOSE 8765
CMD ["/app/.venv/bin/mystichess"]

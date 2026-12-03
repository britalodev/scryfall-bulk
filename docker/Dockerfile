# Imagem do servidor MCP do Scryfall Bulk.
#
# Build:
#   docker build -f docker/Dockerfile -t scryfall-bulk-mcp:0.1.0 .
#
# A imagem NÃO traz o snapshot: ele é baixado pelo próprio servidor (ou pelo
# CronJob de sync) e vive num volume. A imagem fica pequena (~150 MB).
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependências primeiro (cache de layer melhor).
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir . \
    && apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --system --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /data
USER appuser

# O snapshot (SQLite) e os .gz em cache moram aqui: monte um volume em /data.
ENV SCYFALL_BULK_HOME=/data \
    SCYFALL_BULK_DB=/data/scryfall.sqlite3 \
    MCP_TRANSPORT=http \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8000 \
    MCP_PATH=/mcp \
    LOG_LEVEL=INFO

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:8000/healthz" -o /dev/null -w "%{http_code}" | grep -qE '^(200|405|406)$' || exit 1

CMD ["python", "-m", "scryfall_bulk.server"]

# Build context: repository root (needs ai/datasets). See docker-compose.yml.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATASETS_DIR=/app/ai/datasets

WORKDIR /app/backend

COPY backend/pyproject.toml ./
COPY backend/src ./src
RUN pip install .

COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
COPY ai/datasets /app/ai/datasets

RUN chmod +x /usr/local/bin/docker-entrypoint.sh && useradd --system --no-create-home app
USER app

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '8000')).status == 200 else 1)"
ENTRYPOINT ["docker-entrypoint.sh"]

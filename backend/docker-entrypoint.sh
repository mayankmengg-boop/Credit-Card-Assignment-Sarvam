#!/bin/sh
# Migrate, seed reference data (idempotent), then serve. Hosts such as Render set $PORT; locally it is 8000.
set -e
alembic upgrade head
python -m app.services.seed
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*'

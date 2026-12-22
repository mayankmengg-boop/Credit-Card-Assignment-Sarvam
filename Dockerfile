# Agent worker image for LiveKit Cloud (`lk agent create` / `lk agent deploy`, run from the repo root).
# The lk CLI always builds ./Dockerfile with the current directory as context, so this file lives at the
# root, next to requirements.txt (the CLI refuses a directory without a Python/Node manifest). It skips
# anything in .gitignore/.dockerignore and all .env.* files. Local compose uses
# agent/Dockerfile instead. LiveKit Cloud injects LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET.
# See DEPLOYMENT.md, step 4.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PROMPT_PATH=/app/ai/prompts/sales_agent.md

WORKDIR /app

COPY requirements.txt ./
COPY agent/pyproject.toml ./agent/pyproject.toml
COPY agent/src ./agent/src
RUN pip install -r requirements.txt

COPY ai/prompts /app/ai/prompts

RUN useradd --system --create-home app
USER app

CMD ["python", "-m", "nivara_agent", "start"]

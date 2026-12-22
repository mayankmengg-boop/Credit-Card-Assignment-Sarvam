# Build context: repository root (needs ai/prompts). See docker-compose.yml.
# Local compose and evals only. For LiveKit Cloud, run `lk agent create` / `lk agent deploy` from the repo
# ROOT, which builds ../Dockerfile. Running lk inside agent/ builds this file without ai/ and fails.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PROMPT_PATH=/app/ai/prompts/sales_agent.md

WORKDIR /app/agent

COPY agent/pyproject.toml ./
COPY agent/src ./src
RUN pip install ".[eval]"

COPY ai/prompts /app/ai/prompts
# Offline eval harness (make eval): scenarios + runner. Reports are written to a mounted volume.
COPY ai/datasets/eval_scenarios.yaml /app/ai/datasets/eval_scenarios.yaml
COPY ai/evaluators /app/ai/evaluators

RUN useradd --system --create-home app
USER app

CMD ["python", "-m", "nivara_agent", "start"]

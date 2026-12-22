# Developer shortcuts. The stack runs in Docker; tests run in local venvs (see README, "Development").
.PHONY: up down logs venvs test test-backend test-agent lint frontend-build eval eval-rules eval-dry

UID_GID = EVAL_UID=`id -u` EVAL_GID=`id -g`

up:              ## Start the whole stack: app on http://localhost:5173
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f backend agent

venvs:           ## Create backend/.venv and agent/.venv with dev dependencies (Python 3.12)
	cd backend && python3.12 -m venv .venv && .venv/bin/pip install -q -e '.[dev]'
	cd agent && python3.12 -m venv .venv && .venv/bin/pip install -q -e '.[dev]'

test: test-backend test-agent

test-backend:    ## Unit + integration tests; uses the compose db (nivara_test database)
	docker compose up -d db
	cd backend && .venv/bin/pytest -q

test-agent:      ## Agent + eval-harness unit tests (no services needed)
	cd agent && .venv/bin/pytest -q

lint:            ## ruff + mypy --strict + TypeScript
	cd backend && .venv/bin/ruff check src tests && .venv/bin/mypy src
	cd agent && .venv/bin/ruff check src tests ../ai/evaluators && .venv/bin/mypy src
	cd frontend && npm run typecheck

frontend-build:
	cd frontend && npm ci && npm run build

eval:            ## 15 scenarios, OpenAI text model + LLM judge (needs OPENAI_API_KEY and `make up`)
	$(UID_GID) docker compose --profile eval run --rm --build evals

eval-rules:      ## Same, rule checks only (no judge cost)
	$(UID_GID) docker compose --profile eval run --rm --build evals --no-judge

eval-dry:        ## Harness self-test with a scripted stand-in LLM (no OpenAI key needed)
	$(UID_GID) docker compose --profile eval run --rm --build evals --dry-run

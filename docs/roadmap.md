# Implementation Plan (2 days)

Each slice is vertical: it touches every layer it needs and ends in something demonstrable. A slice is **done** when its verification steps pass, its tests are green, and the docs or contract are updated if anything changed.

## Gate 0: approvals (before any code)
- [x] Domain model approved → `docs/database/schema.dbml`, `data-model.md`, `migrations.md` written
- [x] API contract approved

## Day 1

### S0. Repo skeleton and compose (≈1.5 h): ✅ done
Repo layout (`backend/`, `agent/`, `frontend/`, `ai/`, `docs/`, `infrastructure/scripts/`), `docker-compose.yml` with `db`, `livekit`, `backend`, `agent`, `frontend`, plus `.env.example` and a README quick-start. Backend `/healthz` and `/readyz`. Alembic baseline.
**Verify:** `docker compose up` → `/readyz` 200. The LiveKit WS port answers. The frontend shows the landing page.

### S1. Walking skeleton: voice + grounded FAQ (≈4 h) ← *proves the architecture*: ✅ done (live voice with a real OpenAI key not yet run, see README)
- Email/password register and login, cookie, `/me` (FR-AUTH-1, 2, 4).
- `POST /call-sessions` → room + token + dispatch (FR-CALL-1, 4).
- Agent worker on OpenAI Realtime: greeting with AI disclosure, `search_knowledge_base` tool, transcript and trace flush, status transitions.
- KB seed (about 40 articles) + embeddings + pgvector search.
- Minimal `/call` UI: Talk, visualiser and state, End.

**Verify:** sign up, then talk. The agent greets you and says it is an AI. Ask *"What's the late payment fee?"* and the agent answers with the KB figure. The DB has `active→ended` status, transcript rows and the `tool_call` + `tool_result` trace. Integration tests for auth and sessions are green.

### S2. Catalog, discovery, recommendation, eligibility (≈3 h): ✅ done (voice scenarios still to run with a real key)
Card seed, `/cards`, `update_customer_profile`, `recommend_cards`, `get_card_details`, `check_eligibility`, and the full sales-stage prompt. Unit tests for the scorer and eligibility.
**Verify:** scenarios 2, 5, 6 and 8 by voice.

### S3. Lead capture and callback (≈2 h): ✅ done (voice scenarios still to run with a real key)
`create_lead` (both types), phone normalisation, consent, window validation with suggestions, dedupe, reference.
**Verify:** scenarios 13 and 14 by voice. Unit tests for the validators. Integration tests for dedupe and `consent_required`.

## Day 2

### S4. Objections, guardrails, redaction, limits (≈2 h): ✅ done (voice scenarios still to run with a real key)
Objection playbook in the prompt, scope guardrails, redaction at the write boundary, 9- and 10-minute timers, daily quota, expiry sweep.
**Verify:** scenarios 9–12 and 15 by voice. Redaction unit tests. A quota integration test.

### S5. Admin area (≈3 h): ✅ done
Admin role from `ADMIN_EMAILS`. Leads list, detail and status update. Sessions list and detail (profile, transcript, trace). Users list. Stats.
**Verify:** J9 and J10 acceptance criteria. 403 for a customer. Invalid transition returns 409.

### S6. Google OAuth (≈1.5 h): ✅ done (verified with a mocked Google; a real Google test account still to try)
OIDC + PKCE (httpx + PyJWT, JWKS-verified id_token), account linking.
**Verify:** J1 AC4 and AC5 with a real Google test account.

### S7. Retention purge (≈0.5 h): ✅ done
Hourly job, plus `transcript_purged_at` shown in the admin UI.
**Verify:** an integration test with back-dated rows (J11).

### S8. Eval harness + 15 scenarios + README (≈2.5 h): ✅ harness done and dry-run verified; the scored run needs an OpenAI key
Runner, rule checks, LLM judge, report. Final README: setup, Google client creation, demo script, known limitations.
**Verify:** `make eval` (or `docker compose --profile eval run --rm evals`) produces a report with at least 13 of 15 passing.

## Cut-line if behind schedule
Drop, in this order: S5 stats → S6 Google OAuth (keep email/password) → S8 judge (keep the rule checks) → S5 users list. **Never cut:** grounding, consent, redaction, tracing.

## Post-MVP backlog
Cloud deployment (LiveKit Cloud + Fly/Render + Vercel) · HTTPS · live captions and a text fallback for accessibility · Hindi and Hinglish · self-service data export and deletion · admin editing of the catalog and KB · calendar and CRM integration · OpenTelemetry · MCP server exposing catalog and KB.

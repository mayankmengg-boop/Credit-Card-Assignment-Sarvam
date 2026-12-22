# Data Model Notes

The authoritative column list is [schema.dbml](schema.dbml). This page records **why** the schema looks the way it does and **which layer enforces each rule**.

## Ownership

| Tables | Written by | Through |
|---|---|---|
| `users`, `oauth_identities` | Backend auth service | `/api/v1/auth/*` |
| `card_products`, `knowledge_articles` | Backend seed loader at startup | `ai/datasets/*.yaml` (idempotent upsert by `content_hash`) |
| `call_sessions` | Backend (create, user end, sweeps) + agent (active, ended, usage) | `/api/v1/call-sessions`, `/internal/v1/sessions/{id}/status` |
| `needs_profiles`, `transcript_turns`, `trace_events` | Agent worker | `/internal/v1/sessions/{id}/{profile,events}` |
| `leads` | Agent (create/dedupe), admin (status/notes) | `/internal/v1/sessions/{id}/leads`, `/api/v1/admin/leads/{id}` |

## Where each invariant is enforced

| # (domain-model.md) | Invariant | DB | Service |
|---|---|:-:|:-:|
| 1 | Email unique, lower-case | `UNIQUE`, `CHECK email = lower(email)` | lower-cases input |
| 2 | One open session per user | partial unique index | catches `IntegrityError` → `409 session_already_active` |
| 3 | ≤ 10 sessions per IST day | n/a | count since IST midnight before insert |
| 4 | `ended_at ≥ started_at` | `CHECK` | n/a |
| 5 | Monotonic, unique `seq`; writes only while active (+60 s) | `UNIQUE (session_id, seq)` | status and grace check |
| 6 | Lead consent | `CHECK consent_contact = true`, `NOT NULL consent_captured_at` | `422 consent_required` |
| 7 | Phone format | `CHECK` regex | normaliser → `422 invalid_phone` |
| 8 | Application needs card, callback needs window | `CHECK`s | window business rules |
| 9 | One open lead per (user, type, card) | partial unique index on `COALESCE(card_slug,'')` | upsert path |
| 10 | Lead status graph | n/a | transition table → `409` |
| 11 | No unredacted identifiers | n/a | redaction at the write boundary |
| 12 | Reference data read-only | No runtime write endpoints | n/a |

## Retention

Hourly job, `RETENTION_DAYS=30`. For each `call_sessions` row with `created_at < now() - 30 days` and `transcript_purged_at IS NULL`:
1. `DELETE` its `transcript_turns`, `trace_events` and `needs_profiles` rows.
2. `SET transcript_purged_at = now()`.

Session metadata (status, timings, usage, recommended card) and `leads` are kept.

## Sweeps (same background loop, every minute)

- `created` for more than 2 minutes → `expired` (`end_reason=expired`).
- `active` for longer than max duration + 2 minutes (agent died without reporting) → `failed` (`end_reason=error`).

## Types and conventions

- Money is stored as **integer rupees** (`integer`/`bigint`). There are no paise in this domain.
- Percentages use `numeric(5,2)`.
- Enums are `text` + `CHECK` rather than Postgres `ENUM` types, so adding a value is a simple migration.
- JSONB is used only for read-mostly nested data: card rewards and eligibility, trace payloads, usage.

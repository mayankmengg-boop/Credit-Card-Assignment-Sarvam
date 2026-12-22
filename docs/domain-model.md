# Domain Model

> Status: **DRAFT, needs approval before the database contract (`docs/database/*`) is written.**

## Bounded areas and ownership

| Area | Entities | Writer | Readers |
|---|---|---|---|
| **Identity** | User, OAuthIdentity | Backend auth module | Backend |
| **Product** (reference data) | CardProduct, KnowledgeArticle | Seed scripts only (files in `ai/datasets/`) | Agent (via internal API), Customer UI (catalog), Admin |
| **Conversation** | CallSession, NeedsProfile, TranscriptTurn, TraceEvent | Backend (lifecycle) + Agent worker (content, via internal API) | Admin. The owning customer sees only session metadata |
| **Sales** | Lead | Agent worker (create/update via internal API), Admin (status/notes) | Admin |

The backend is the **only process that touches PostgreSQL**. The agent worker is stateless and writes through `/internal/v1/*`.

## Entity relationships

```mermaid
erDiagram
    USER ||--o{ OAUTH_IDENTITY : "has"
    USER ||--o{ CALL_SESSION : "starts"
    USER ||--o{ LEAD : "owns"
    CALL_SESSION ||--o| NEEDS_PROFILE : "captures"
    CALL_SESSION ||--o{ TRANSCRIPT_TURN : "contains"
    CALL_SESSION ||--o{ TRACE_EVENT : "contains"
    CALL_SESSION ||--o{ LEAD : "originates"
    CARD_PRODUCT ||--o{ LEAD : "interest in"
    CARD_PRODUCT ||--o{ KNOWLEDGE_ARTICLE : "about (optional)"
    CARD_PRODUCT ||--o{ CALL_SESSION : "recommended (optional)"
```

## Entities

### User
| Field | Meaning |
|---|---|
| id | UUID |
| email | Unique, stored lower-cased |
| full_name | Display and lead pre-fill |
| password_hash | argon2id. Null for Google-only accounts |
| role | `customer` \| `admin` |
| created_at, last_login_at | Timestamps (UTC) |

### OAuthIdentity
`provider` (`google`), `subject` (Google `sub`), `user_id`, `email_at_link`. Unique (`provider`, `subject`).

### CardProduct (reference)
`slug` (PK), `name`, `tier` (entry/mid/travel/premium), `joining_fee_inr`, `annual_fee_inr`, `fee_waiver_spend_inr` (nullable), `finance_charge_monthly_pct`, `rewards` (structured list), `benefits` (list), `eligibility` {`min_age`, `max_age`, `min_annual_income_inr`, `min_cibil_band`, `allowed_employment`, `fd_backed_option`}, `best_for` (tags such as `travel`, `online_shopping`), `is_active`, `version`.

### KnowledgeArticle (reference)
`id` (stable slug e.g. `fees-late-payment`), `category`, `question`, `answer`, `card_slug` (nullable = applies to all), `embedding` (vector 1536), `version`.

### CallSession
| Field | Meaning |
|---|---|
| id | UUID. Also the LiveKit room name (`call-<id>`) |
| user_id | Owner |
| status | See lifecycle |
| started_at / ended_at | When the agent joined / when the call ended |
| end_reason | `user_hangup` \| `agent_end` \| `max_duration` \| `disconnect` \| `error` \| `expired` |
| recommended_card_slug | Last card the agent recommended (nullable) |
| model, voice | Realtime model and voice used |
| usage | Input/output audio and text tokens, duration in seconds |
| transcript_purged_at | Set by the retention job |

### NeedsProfile (1:1 with CallSession, built from the conversation only, D13)
`employment_type` (`salaried`/`self_employed`/`student`/`retired`/`homemaker`/`other`), `annual_income_inr` (int, approximate), `age` (int), `city`, `spend_categories` (set of `online_shopping`, `travel_domestic`, `travel_international`, `dining`, `fuel`, `groceries`, `utilities`, `entertainment`), `travel_frequency` (`rarely`/`few_times_year`/`monthly_plus`), `existing_cards_count`, `cibil_band` (`no_history`/`lt_650`/`650_699`/`700_749`/`750_plus`/`unknown`), `primary_goal` (free text, ≤ 200 chars), `updated_at`.

### TranscriptTurn
`session_id`, `seq` (monotonic per session), `speaker` (`user`/`agent`), `text` (already redacted), `interrupted` (bool), `occurred_at`.

### TraceEvent
`session_id`, `seq`, `type` (`tool_call`/`tool_result`/`state_change`/`metrics`/`error`/`guardrail`), `name` (e.g. tool name), `payload` (JSON, redacted), `latency_ms` (nullable), `occurred_at`.

### Lead
| Field | Meaning |
|---|---|
| id | UUID |
| reference | Human-friendly `NB-` + 6 Crockford base32 chars. Unique |
| user_id, session_id | Owner and origin (session_id nullable after manual admin ops; not cleared by purge) |
| lead_type | `application` \| `callback` |
| card_slug | Required for `application`, optional for `callback` |
| full_name, phone_e164, email, city | Contact details |
| employment_type, annual_income_inr | Snapshot from the profile at lead time |
| callback_start, callback_end | Required for `callback` |
| consent_contact, consent_text_version, consent_captured_at | Consent record |
| summary | ≤ 500 chars, written by the agent: needs and what was discussed |
| status | See lifecycle |
| admin_notes | Free text |
| created_at, updated_at, status_changed_at | |

## Lifecycles

**CallSession**
```
created ──agent joins──▶ active ──(hangup | agent_end | max_duration | disconnect)──▶ ended
   │                        └──(fatal error)──▶ failed
   └──no join in 2 min──▶ expired
```
Terminal states: `ended`, `failed`, `expired`. No transitions out of a terminal state.

**Lead**
```
new ──▶ contacted ──▶ converted
 │          └───────▶ closed
 └──────────────────▶ closed
```
Allowed: `new→contacted`, `new→closed`, `contacted→converted`, `contacted→closed`. `converted` and `closed` are terminal.

## Invariants

1. Email is unique case-insensitively. A user has a password hash or at least one OAuth identity.
2. A user has **at most one** session in `created` or `active`.
3. A user has **at most 10** sessions created per IST calendar day.
4. `ended_at ≥ started_at`, and duration ≤ max duration + 30 s grace.
5. `TranscriptTurn.seq` and `TraceEvent.seq` are unique and increasing within a session. Content can only be written while the session is `active`, or within 60 s after it ends (late flush).
6. A lead **always** has `consent_contact = true` with `consent_captured_at` set. There is no lead without consent.
7. `phone_e164` matches `^\+91[6-9]\d{9}$`.
8. `lead_type = application` ⇒ `card_slug` is not null. `lead_type = callback` ⇒ the callback window is set and valid (FR-LEAD-5) **at creation time**.
9. At most one open (`new`/`contacted`) lead per (`user_id`, `lead_type`, `card_slug`).
10. Lead status changes follow the lifecycle graph only.
11. No stored text field contains an unredacted Aadhaar, PAN or card number (enforced at the write boundary in the backend, not trusted to the agent).
12. Reference data (cards, KB) is read-only at runtime.

## Sensitive data and retention

| Data | Class | Where | Retention |
|---|---|---|---|
| Email, full name | PII | User, Lead | Until account deletion (manual for MVP) |
| Phone, city, income, employment, age, CIBIL band | PII / financial profile | Lead, NeedsProfile | Lead: until admin deletes. NeedsProfile: 30 days, purged with the transcript |
| Transcripts, trace payloads | PII-bearing conversation data | TranscriptTurn, TraceEvent | **30 days**, then hard-deleted |
| Password hash | Credential | User | Account lifetime |
| Google `sub` | Identifier | OAuthIdentity | Account lifetime |
| Audio | n/a | **Never stored** | n/a |
| Aadhaar, PAN, card number, OTP | Prohibited | Redacted before storage | Never stored |

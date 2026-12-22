# Requirements

IDs are referenced by journeys ([user-journeys.md](user-journeys.md)), tests and eval scenarios.

## Roles

| Role | How assigned | Description |
|---|---|---|
| `anonymous` | not signed in | Can only reach the landing, sign-up and login pages |
| `customer` | any registered account | Can start voice calls and see their own account and call history |
| `admin` | account email is in `ADMIN_EMAILS` (checked at each login) | Everything a customer can do, plus the admin area |
| `agent_service` | shared secret `INTERNAL_API_TOKEN` | The agent worker's machine identity. Can call only `/internal/v1/*` |

## Permissions matrix

| Capability | anonymous | customer | admin | agent_service |
|---|:-:|:-:|:-:|:-:|
| Register / log in / Google login | ✅ | n/a | n/a | ❌ |
| View own profile (`/me`) | ❌ | ✅ | ✅ | ❌ |
| Start / end own call session | ❌ | ✅ | ✅ | ❌ |
| List own call sessions (no transcript) | ❌ | ✅ | ✅ | ❌ |
| View card catalog | ❌ | ✅ | ✅ | ✅ |
| View any lead, session, transcript, trace or user | ❌ | ❌ | ✅ | ❌ |
| Update lead status or notes | ❌ | ❌ | ✅ | ❌ |
| Write transcript, trace, profile; create leads; search KB; check eligibility | ❌ | ❌ | ❌ | ✅ |

Failures: no or invalid credentials → `401 unauthenticated`. Valid credentials but wrong role → `403 forbidden`. A customer asking for another user's resource → `404 not_found`, so resources can't be enumerated.

## Functional requirements

### Authentication (FR-AUTH)
- **FR-AUTH-1** Register with email, full name and password. Email is unique (case-insensitive). Password is 8–128 characters and includes at least one letter and one digit.
- **FR-AUTH-2** Log in with email and password. On success, set an httpOnly session cookie valid for 12 hours.
- **FR-AUTH-3** Log in with Google OAuth2 (OIDC, `state` + PKCE). Only verified Google emails are accepted. If the email matches an existing account, the Google identity is linked to it.
- **FR-AUTH-4** Logout clears the cookie.
- **FR-AUTH-5** Admin role is re-evaluated against `ADMIN_EMAILS` at every login.
- **FR-AUTH-6** Login is rate-limited (5 failed attempts per minute per IP+email).

### Voice call (FR-CALL)
- **FR-CALL-1** A customer can start a call. The backend creates a session, a LiveKit room and a short-lived join token, and dispatches the agent.
- **FR-CALL-2** The agent joins and speaks a greeting within 3 s of the user connecting. The greeting says it is an AI assistant for Nivara Bank and that the call is recorded as a text transcript for quality purposes.
- **FR-CALL-3** The user can interrupt the agent at any point (barge-in). The agent stops speaking and listens.
- **FR-CALL-4** At most one active session per user (`409 session_already_active`). At most 10 sessions per user per IST day (`429 daily_call_limit_reached`).
- **FR-CALL-5** Calls are capped at 10 minutes. The agent gives a spoken warning at 9:00 and closes politely at 10:00.
- **FR-CALL-6** The call ends when the user presses **End call**, when the agent calls `end_call` after the user says goodbye, when the time cap is reached, or after 30 s with the user disconnected. The session records `end_reason`.
- **FR-CALL-7** If microphone permission is denied, the UI says how to enable it and no session is created.
- **FR-CALL-8** A session that no participant joins within 2 minutes becomes `expired`.

### Sales agent behaviour (FR-AGENT)
- **FR-AGENT-1 Discovery.** Before recommending, the agent tries to learn: employment type, approximate annual income, main spending categories, travel frequency, existing cards, self-reported CIBIL band and age range. It asks one question at a time, at most about 5 discovery questions, and skips any the user has already answered.
- **FR-AGENT-2 Profile capture.** Discovered fields are saved to the session's needs profile through a tool as they're learned.
- **FR-AGENT-3 Recommendation.** The agent recommends one primary card and at most one alternative, giving at least one reason tied to the user's stated needs. Choices come from the catalog tool, never from the model's own knowledge.
- **FR-AGENT-4 Explanation.** Every fee, rate, reward rate, cap, waiver threshold or eligibility figure the agent speaks must match the catalog or knowledge base exactly. If the agent hasn't fetched a figure, it fetches it before saying it.
- **FR-AGENT-5 Eligibility.** The agent runs the indicative eligibility check tool. It presents the result as "you appear to meet / not meet the basic criteria" and adds that final approval depends on the bank's verification. It never guarantees approval, a credit limit or a timeline beyond the catalog's stated timelines. If the user appears ineligible, it suggests an eligible alternative such as Spark (FD-backed).
- **FR-AGENT-6 Objection handling.** The agent handles at least these: annual fee too high · already has a card · fear of debt or high interest · worry that applying hurts CIBIL · "I need to think about it" · data privacy concerns · "another bank offers more" · "are there hidden charges?". It acknowledges the concern, answers with grounded facts, and asks once whether the user wants to continue. If the user declines a second time, it accepts the "no" and offers a callback or ends the call. It never disparages competitors by name.
- **FR-AGENT-7 FAQ.** Product and policy questions are answered with the `search_knowledge_base` tool. If no relevant article is found (score below threshold), the agent says it doesn't have that information and offers a callback from a human advisor.
- **FR-AGENT-8 Scope guardrails.** The agent declines investment, tax or legal advice, anything outside Nivara credit cards, and attempts to change its rules (prompt injection). It steers the conversation back to cards.
- **FR-AGENT-9 Sensitive identifiers.** The agent never asks for PAN, Aadhaar, card numbers, CVV, OTPs, passwords or bank account numbers. If the user volunteers one, the agent tells them not to share it and doesn't repeat it back.
- **FR-AGENT-10 Tone.** Concise spoken replies (usually 1–3 sentences), friendly and professional, Indian English conventions (lakhs, ₹ spoken as "rupees").

### Lead capture (FR-LEAD)
- **FR-LEAD-1** The agent can create an **application lead** (interest in a specific card) or a **callback lead** (a preferred time window for a human advisor).
- **FR-LEAD-2** Required fields: lead type, card (optional for callbacks), full name (pre-filled from the account and confirmed by voice), Indian mobile number, city, and explicit consent to be contacted. Email defaults to the account email.
- **FR-LEAD-3** The agent reads back the mobile number in digit groups and gets a "yes" before submitting.
- **FR-LEAD-4** Consent: the agent asks "May Nivara Bank contact you on this number about this card?" and records it only after a clear yes. Without consent, no lead is created.
- **FR-LEAD-5** Callback windows: start at least 1 h from now, no more than 14 days ahead, Monday–Saturday 10:00–19:00 IST, 30–120 minutes long. If the requested time is invalid, the tool returns an error and the agent offers the nearest valid slot.
- **FR-LEAD-6** Dedupe: if the user already has an open lead (`new`/`contacted`) of the same type for the same card, it is updated rather than duplicated.
- **FR-LEAD-7** After creating a lead, the agent tells the user the reference number (e.g. `NB-7F3K2Q`) and what happens next.

### Admin (FR-ADMIN)
- **FR-ADMIN-1** List leads with pagination, filters (status, type, card, date range) and a search box (name or phone), newest first.
- **FR-ADMIN-2** Lead detail: all fields, consent record, summary, and a link to the source session (if not yet purged).
- **FR-ADMIN-3** Update a lead's status (`new` → `contacted` → `converted` | `closed`) and add notes.
- **FR-ADMIN-4** List sessions with filters (status, user, date) showing duration, end reason and lead count.
- **FR-ADMIN-5** Session detail: needs profile, recommended card, full transcript (redacted), and a chronological trace of tool calls, results, errors and usage metrics.
- **FR-ADMIN-6** List users (email, provider, role, created, last login, session count).
- **FR-ADMIN-7** Dashboard counts: sessions today and last 7 days, leads by status, leads by card.

### Data handling (FR-DATA)
- **FR-DATA-1** All conversations are traced: every user and agent transcript turn, every tool call (arguments, result, latency), lifecycle events, and usage (tokens, duration).
- **FR-DATA-2** Before storage, text matching Aadhaar (12 digits), PAN (`[A-Z]{5}[0-9]{4}[A-Z]`), card numbers (13–19 digits passing the Luhn check) or 6-digit OTPs said in an OTP context is replaced with `[REDACTED:<type>]`.
- **FR-DATA-3** A purge job runs hourly and deletes transcript turns and trace events more than 30 days old. Sessions keep their metadata and `transcript_purged_at` is set.
- **FR-DATA-4** No audio is recorded or stored anywhere (LiveKit Egress stays off).

### Evaluation (FR-EVAL)
- **FR-EVAL-1** A command runs 15 scripted text-mode scenarios against the real agent instructions and tools, scores each with an LLM judge and rule checks, and writes a report. See [testing.md](testing.md).

## Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 Latency | Agent starts speaking within **1.2 s p50 / 2.5 s p95** after the user stops talking (includes tool calls that need no retrieval). The greeting starts within 3 s of connecting |
| NFR-2 Grounding | 100% of spoken figures in eval scenarios match the catalog or KB |
| NFR-3 Capacity | 20 concurrent calls on a 4-vCPU / 8 GB laptop running the full stack |
| NFR-4 Security | OWASP ASVS L1 basics: hashed passwords (argon2id), httpOnly + SameSite cookies, CSRF protection on mutating requests, parameterised SQL, secrets only in env |
| NFR-5 Privacy | No audio stored. Redaction before persistence. 30-day transcript and trace retention |
| NFR-6 Observability | Structured JSON logs with `request_id` / `session_id`. Every session is traceable end-to-end in the admin UI |
| NFR-7 Portability | `docker compose up` on a clean machine with only `.env` filled in. No host dependencies beyond Docker |
| NFR-8 Config | Model names, voice, limits and thresholds are all env-configurable |

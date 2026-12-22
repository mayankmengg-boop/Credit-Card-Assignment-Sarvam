# Project Brief: Nivara Bank Voice Card Advisor

> Status: **DRAFT v0.2, awaiting approval** · Date: 2026-12-21 · Deadline: 2 days (take-home / portfolio)

## 1. Problem

Nivara Bank (fictional, Indian) wants a voice salesperson for credit cards that is always available. A signed-in visitor opens the web app and talks to it live. The agent:

1. finds out what the visitor needs,
2. recommends a suitable Nivara card,
3. explains features, fees, rewards and eligibility using only approved product data,
4. answers questions from a curated FAQ knowledge base,
5. handles common objections honestly, without pressure, and
6. ends with a concrete next step: an **application lead** or a **callback request** from a human advisor.

Bank staff (admins) review every lead and every conversation trace.

## 2. Target users

| User | Goal |
|---|---|
| **Prospect** (signed-in customer) | Find the right card, understand the costs and benefits, and apply or book a callback without filling in forms |
| **Admin** (bank sales/ops) | See qualified leads with context, update their status, and review conversations for quality and compliance |
| **Evaluator** (reviewer of the assignment) | Run the required scenarios live and check that the agent stays grounded and compliant |

## 3. Decisions confirmed by the product owner

| # | Decision |
|---|---|
| D1 | Fictional bank with an Indian setting: ₹, CIBIL, income in lakhs, RBI and DPDP sensibilities |
| D2 | "Start an application" means **creating a lead record** with interest and basic details. No credit decision and no KYC |
| D3 | **Login required**: email + password account, or Google OAuth2 |
| D4 | English only. Desktop and mobile browsers |
| D5 | Demo scale: tens of people talking at once |
| D6 | **Every conversation is traced** (transcript, tool calls, events). Transcripts and traces are kept **30 days**. **No audio is stored** |
| D7 | Compliance safeguards as proposed (AI disclosure, no approval guarantees, grounded figures, consent before callback) |
| D8 | Public app, but every call needs an authenticated user |
| D9 | **Voice only** for customers: no text-chat fallback |
| D10 | Speech-to-speech: **LiveKit Agents + OpenAI Realtime** |
| D11 | **Local Docker only** (docker compose). Cloud deployment comes later |
| D12 | Leads are stored in **PostgreSQL (Docker)**. An **admin page** shows everything |
| D13 | The customer profile comes **only from what the person says during the call** |
| D14 | An offline **eval set of about 15 scenario scripts** |

## 4. Remaining assumptions (defaults applied unless you object)

| # | Assumption | Default |
|---|---|---|
| A1 | Bank name | "Nivara Bank" (fictional; easy to rename) |
| A2 | Retention scope | The 30-day purge covers transcripts and trace events. **Leads are business records** and are kept until an admin deletes them. A lead keeps a short text summary so it still makes sense after its transcript is purged |
| A3 | Admin role | Granted to accounts whose email is listed in the `ADMIN_EMAILS` env var. There is no admin-management UI |
| A4 | Abuse limits | 1 call at a time per user, 10 calls per user per day, 10 minutes per call (warning at 9 minutes) |
| A5 | Customer UI during a call | Shows agent state (listening, thinking, speaking), mute, end call and a timer. **No live captions** (D9). Transcripts are visible only to admins |
| A6 | Account basics | No email verification, password reset or MFA in the MVP |
| A7 | Mobile testing | Browsers allow the microphone only on `localhost` or over HTTPS, so testing from a phone on the LAN needs a tunnel (e.g. `cloudflared`) until we deploy |
| A8 | Agent voice | Uses an OpenAI Realtime stock voice (no Indian-accented voice available), set by `OPENAI_REALTIME_VOICE` |

## 5. Constraints

- **2-day delivery.** Scope is cut in this order if time runs short: eval polish, then admin stats, then Google OAuth (email/password stays).
- Cost per call minute matters (Realtime is priced per audio token), so the limits in A4 apply.
- No real bank branding, real customer data or real credit bureau calls.

## 6. Document map

| Doc | Purpose |
|---|---|
| [mvp-scope.md](mvp-scope.md) | Scope statement, what's in and out, platforms, scale, seed catalog |
| [requirements.md](requirements.md) | Functional and non-functional requirements, roles and permissions |
| [user-journeys.md](user-journeys.md) | Journeys with acceptance criteria and edge cases |
| [domain-model.md](domain-model.md) | Entities, lifecycles, invariants, sensitive data |
| [architecture.md](architecture.md) | Stack, components, flows, agent design |
| [security.md](security.md) | Threat model, privacy, compliance |
| [api/openapi.yaml](api/openapi.yaml), [api/errors.md](api/errors.md) | API contract |
| [testing.md](testing.md) | Test strategy and the 15 eval scenarios |
| [roadmap.md](roadmap.md) | Vertical slices and the 2-day plan |
| `database/*` | **Pending.** Written after the domain model is approved |

# MVP Scope

## Scope statement

A web app that runs locally with Docker. A **signed-in** user starts a **real-time voice call** with an AI sales advisor for the fictional Nivara Bank. The advisor learns the user's needs, recommends one of five Nivara credit cards, answers questions about fees, rewards, eligibility and common FAQs using only the seeded catalog and knowledge base, handles objections, and records an **application lead** or a **callback request** with explicit consent. Every conversation is traced for 30 days. Admins review leads and traces in an admin area.

## In scope

| Area | Capability |
|---|---|
| Accounts | Register and log in with email + password. Google OAuth2 login. Logout. Admin role from env allow-list |
| Voice call | Browser mic → LiveKit room → agent worker on OpenAI Realtime. The user can interrupt the agent (barge-in). Agent state indicator, mute, end call, 10-minute cap |
| Sales conversation | AI disclosure at the start → needs discovery → recommendation (primary card + optional alternative) → explanation → objection handling → close (application or callback) |
| Grounding | Card catalog as structured data, read through tools. FAQ knowledge base searched with pgvector. The agent says "I don't know" for anything not covered and offers a callback |
| Eligibility | Indicative, rules-based pre-check (age, income, employment, self-reported CIBIL band). **Never presented as an approval** |
| Lead capture | Application-interest lead or callback lead (time window). Phone read back for confirmation. Explicit verbal consent recorded |
| Tracing | Transcript turns, tool calls and results, session lifecycle and usage metrics, all stored per session |
| Admin area | Leads list with filters, lead detail, status updates. Sessions list, session detail (profile, transcript, trace). Users list. Basic counts |
| Data hygiene | Aadhaar, PAN and card-number patterns redacted before storage. Transcripts and traces auto-purged after 30 days |
| Quality | Unit and integration tests, plus an offline eval set of 15 scenarios scored by an LLM judge |
| Runtime | `docker compose up` brings up the whole stack locally |

## Out of scope (MVP)

- Real KYC, credit bureau pulls, credit decisions, card issuance or payments
- Languages other than English. Text-chat fallback. Live captions for customers
- Storing audio or recordings
- Cloud deployment, CI/CD, TLS, CDN
- Email verification, password reset, MFA, account self-deletion
- CRM, calendar, SMS or email integrations (a callback is a stored time window)
- Admin editing of the catalog or knowledge base (both are seeded from files in the repo)
- Outbound calling, telephony (PSTN/SIP), multiple agents or agent handoff
- Analytics dashboards beyond simple counts

## Platforms

- **Browsers:** current Chrome, Edge, Firefox and Safari on desktop; Chrome on Android and Safari on iOS (needs HTTPS or a tunnel, see brief A7).
- **Runtime:** Docker Engine + Compose v2 on Linux or macOS. Needs internet access to OpenAI.

## Expected scale

- Up to **20 concurrent calls**, a few hundred users, about 1,000 sessions a month.
- One agent-worker container (LiveKit Agents runs each job in its own process) and one backend container.

## Smallest useful release (walking skeleton)

> A signed-in user clicks **Talk to an advisor**. The agent greets them and says it is an AI. The user asks one FAQ question, and the agent answers from the knowledge base through a tool call. The transcript and the tool call appear in the database.

This exercises auth, token minting, LiveKit WebRTC, the Realtime model, tool calling, retrieval and trace persistence, which together prove the architecture. See [roadmap.md](roadmap.md) slice S1.

## Seed card catalog (fictional)

Annual income figures are **gross annual**. Fees exclude 18% GST. Finance charge on all cards: **3.75% per month (45% p.a.)** on revolving balances. These figures are fictional.

| Slug | Card | Joining / annual fee | Waiver | Key rewards | Indicative eligibility |
|---|---|---|---|---|---|
| `spark` | Nivara **Spark** | ₹0 / ₹0 | n/a (lifetime free) | 1% cashback on all spends, capped at ₹500/month | Age 18–65. Income ≥ ₹1.8 L, **or** FD-backed (₹20k+ FD) for students or people new to credit. No CIBIL history needed |
| `cashback-plus` | Nivara **Cashback+** | ₹499 / ₹499 | On ₹1.5 L annual spend | 5% online (cap ₹1,500/month), 1% offline | Age 21–60. Income ≥ ₹3 L. CIBIL ≥ 700 |
| `everyday` | Nivara **Everyday** | ₹999 / ₹999 | On ₹2 L annual spend | 5× points on groceries and utilities, 1% fuel surcharge waiver | Age 21–60. Income ≥ ₹3 L. CIBIL ≥ 700 |
| `voyager` | Nivara **Voyager** | ₹2,999 / ₹2,999 | On ₹4 L annual spend | 4 air miles per ₹100, 8 domestic + 4 international lounge visits a year, 1.99% forex markup | Age 23–60. Income ≥ ₹9 L. CIBIL ≥ 750 |
| `signature` | Nivara **Signature** | ₹10,000 / ₹10,000 | On ₹10 L annual spend | 5 points per ₹100, unlimited lounge access, golf, concierge, 0.99% forex | Age 25–65. Income ≥ ₹24 L. CIBIL ≥ 780 |

## Knowledge base coverage (about 40 FAQ entries, all fictional)

Fees and charges (late fee slabs, cash advance, over-limit, GST) · rewards and redemption · eligibility and documents · application process and timelines · billing cycle and payments (minimum due, interest-free period) · EMI conversion · lounge and travel · card management (block, limits, add-on cards) · security and fraud (OTP, disputes, zero liability) · cardholder rights, loosely modelled on RBI card directions (closure within 7 working days, no unsolicited cards or limit increases, one billing-cycle change).

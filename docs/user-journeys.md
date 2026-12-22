# User Journeys & Acceptance Criteria

Format: **Given / When / Then**. Requirement IDs come from [requirements.md](requirements.md).

---

## J1. Sign up and log in (FR-AUTH)

**Happy path (email):** the visitor opens the landing page, clicks **Sign up**, enters name, email and password, and lands on the call page while signed in.

- AC1 Given a new email, when they submit valid data, then the account is created with role `customer` (or `admin` if allow-listed), the session cookie is set, and they are redirected to `/call`.
- AC2 Given an existing account, when the correct credentials are submitted, then the cookie is set and `/me` returns the user.
- AC3 Given the visitor is signed in, when they log out, then the cookie is cleared and `/call` redirects to `/login`.

**Happy path (Google):** the visitor clicks **Continue with Google**, consents, and returns signed in.

- AC4 Given a verified Google email with no account, then an account is created with `auth_provider=google`.
- AC5 Given a verified Google email matching an email/password account, then the Google identity is linked and they're signed in to the same account.

**Failure and edge cases**
| Case | Expected |
|---|---|
| Duplicate email on register | `409 email_already_registered` |
| Weak or invalid password, malformed email | `422 validation_error` with field errors |
| Wrong password | `401 invalid_credentials` (same message whether the email exists or not) |
| More than 5 failed attempts in a minute | `429 rate_limited` with `Retry-After` |
| Google `state` mismatch or unverified email | Redirect to `/login?error=oauth_failed` |
| Expired cookie on an API call | `401 unauthenticated` → frontend redirects to login |

---

## J2. Start and end a voice call (FR-CALL)

**Happy path:** a signed-in user on `/call` clicks **Talk to an advisor**, the browser asks for mic permission, they allow it, the UI shows *Connecting…* then *Listening*, and the agent greets them and says it is an AI.

- AC1 When they click Talk, then `POST /call-sessions` returns `201` with `livekit_url` and a token that expires in 15 minutes or less. The session status is `created`.
- AC2 When the agent joins the room, then the session becomes `active` and the greeting audio starts within 3 s.
- AC3 When the user speaks over the agent, then the agent's audio stops within about 300 ms and it responds to the new input.
- AC4 When the user clicks **End call**, then the room is left, `POST /call-sessions/{id}/end` is sent, and the session becomes `ended` with `end_reason=user_hangup`.
- AC5 At 9:00 the agent warns that about a minute is left. At 10:00 it says goodbye and the session ends with `end_reason=max_duration`.

**Failure and edge cases**
| Case | Expected |
|---|---|
| Mic permission denied | Inline help message. No session created |
| User already has an active session (e.g. another tab) | `409 session_already_active`. UI offers "End other call" |
| 11th call of the day | `429 daily_call_limit_reached` with the reset time |
| Agent worker down or no join within 2 min | UI shows "Advisor unavailable, try again". Session becomes `expired` |
| Network drop for more than 30 s | Session `ended`, `end_reason=disconnect` |
| OpenAI error during the call | Agent says a short apology if it can, session `failed`, error trace event stored |

---

## J3. Needs-based pitch (FR-AGENT-1..3)

**Happy path:** the user says *"I travel abroad a few times a year and want lounge access."* The agent asks about income and existing cards, saves the profile, calls `recommend_cards`, and pitches **Voyager**, explaining that the lounge visits and 1.99% forex markup match their travel. It mentions **Signature** as an alternative only if income suits it.

- AC1 The agent asks no more than 5 discovery questions, one at a time, and doesn't re-ask anything already answered.
- AC2 `update_customer_profile` is called with the discovered fields before the recommendation.
- AC3 The recommended card comes from `recommend_cards` output, and the spoken reason refers to a need the user stated.
- AC4 If the user refuses to share income, the agent recommends based on spending needs and flags that eligibility depends on income.

Edge cases: the user asks for a specific card straight away → the agent skips most discovery and goes to explanation and eligibility. The user's stated needs conflict (wants zero fees and unlimited lounges) → the agent explains the trade-off and lets the user choose.

---

## J4. Explain features, fees, rewards and eligibility (FR-AGENT-4, 5)

- AC1 When asked "What's the annual fee for Voyager?", the agent says ₹2,999 plus GST, waived on ₹4 lakh annual spend, using `get_card_details` output.
- AC2 When asked about eligibility, `check_eligibility` is called with the known profile. The reply uses "appear to meet / not meet" wording plus a reminder that approval needs verification.
- AC3 For an ineligible profile (e.g. ₹2 L income asking for Signature), the agent explains which criterion isn't met and suggests an eligible card.
- AC4 The agent never states a figure that isn't in a tool result from the same conversation.

---

## J5. Objection handling (FR-AGENT-6)

Example: *"₹2,999 a year is too much."*

- AC1 The agent acknowledges the concern, gives a grounded counterpoint (the waiver threshold, a value comparison from catalog figures, or a cheaper alternative), and asks once whether they'd like to continue.
- AC2 If the user declines a second time, the agent stops pitching and offers a callback or a polite close. It doesn't make a third attempt.
- AC3 No competitor bank is named or disparaged.

The objection playbook covers the 8 objections in FR-AGENT-6. Each is tested in the eval set or unit tests on the prompt.

---

## J6. FAQ from the knowledge base (FR-AGENT-7)

- AC1 When asked "What happens if I pay only the minimum due?", `search_knowledge_base` is called and the answer is consistent with the top article (interest at 3.75% per month on the unpaid balance and loss of the interest-free period).
- AC2 When asked something not covered (e.g. "Can I buy crypto with the card?"), the top score is below the threshold, and the agent says it doesn't have that information and offers a callback.
- AC3 Each KB tool call is visible in the session trace, with the query, the article IDs returned and their scores.

---

## J7. Start an application (lead) (FR-LEAD)

**Happy path:** the user says *"I'd like to apply for Cashback+."* The agent confirms the name from the account, asks for the mobile number and city, reads the number back, asks for consent, calls `create_lead(type=application)`, and reads out the reference `NB-XXXXXX`, saying an advisor will contact them within 2 working days to complete the application.

- AC1 The lead is persisted with `status=new`, `consent_contact=true`, `consent_text_version`, `consent_captured_at`, the session link and a summary.
- AC2 The phone number is stored in normalised E.164 form (`+91XXXXXXXXXX`).
- AC3 The agent says the reference out loud and it matches the database record.

**Failure and edge cases**
| Case | Expected |
|---|---|
| Invalid mobile (e.g. 9 digits or starts with 5) | Tool returns `validation_error` and the agent asks again |
| User says "no" to consent | No lead. Agent acknowledges and offers to answer more questions |
| Same open lead already exists | Lead updated (`200`), and the agent says "I've updated your existing request NB-…" |
| User gives PAN or Aadhaar "to speed things up" | Agent declines. Transcript stored with `[REDACTED:pan]` |

---

## J8. Schedule a callback (FR-LEAD-5)

- AC1 *"Call me tomorrow at 4 pm"* (on a weekday) produces a callback lead with a 16:00–17:00 IST window.
- AC2 *"Sunday night at 10"* gets an error from the tool, and the agent offers Monday 10:00–11:00 or another valid time.
- AC3 The agent repeats the window back, with the day of the week, before saving.

---

## J9. Admin reviews leads (FR-ADMIN-1..3)

- AC1 An admin opens `/admin/leads` and sees a paginated list (default 20, max 100), newest first, filterable by status, type, card and date.
- AC2 Changing the status to `contacted` persists, and the list updates.
- AC3 A customer opening `/admin/*` sees a "Not authorised" page. API calls return `403`.
- AC4 An invalid transition (e.g. `closed` → `new`) returns `409 invalid_status_transition`.

## J10. Admin reviews a conversation (FR-ADMIN-4, 5)

- AC1 Session detail shows the profile, a chronological transcript (user and agent), and trace events (tool name, arguments, result summary, latency).
- AC2 For a session older than 30 days, the transcript area shows "Transcript purged on <date>". Metadata and linked leads still show.

## J11. Retention purge (FR-DATA-3)

- AC1 Given transcript and trace rows older than 30 days, when the purge job runs, then they are deleted, `transcript_purged_at` is set, and an audit log line records the counts.
- AC2 Leads aren't deleted by the purge.

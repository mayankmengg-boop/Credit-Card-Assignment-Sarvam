# Error Contract

Every non-2xx response uses **RFC 9457 Problem Details** (`Content-Type: application/problem+json`):

```json
{
  "type": "https://nivara.example/errors/validation_error",
  "title": "Validation failed",
  "status": 422,
  "code": "validation_error",
  "detail": "One or more fields are invalid.",
  "request_id": "01JF...",
  "errors": [ { "field": "phone", "message": "Must be a valid Indian mobile number" } ]
}
```

- `code` is stable and machine-readable. Clients branch on `code`, never on `title` or `detail`.
- `errors[]` is present only for validation errors.
- `request_id` matches the `X-Request-ID` response header and the server logs.
- Internal API errors use the same shape. The agent tool layer passes `code` + `detail` to the model so it can recover (e.g. ask for the phone number again).

## Codes

| HTTP | code | When |
|---|---|---|
| 400 | `bad_request` | Malformed JSON or bad query parameter type |
| 401 | `unauthenticated` | Missing, expired or invalid session cookie or internal token |
| 401 | `invalid_credentials` | Wrong email/password (same response whether the email exists or not) |
| 403 | `forbidden` | Authenticated but lacking the role |
| 403 | `csrf_failed` | Missing `X-Requested-With` or a bad `Origin` on a mutating request |
| 404 | `not_found` | Resource missing **or not owned by the caller** |
| 409 | `email_already_registered` | Registration with an existing email |
| 409 | `session_already_active` | User already has a `created`/`active` session. `detail` includes the session id |
| 409 | `session_not_active` | Writing events or ending a session in a terminal state |
| 409 | `invalid_status_transition` | Lead status change not allowed by the lifecycle |
| 422 | `validation_error` | Schema or field validation failure |
| 422 | `consent_required` | `create_lead` without `consent_confirmed=true` |
| 422 | `invalid_callback_window` | Window outside the rules. Body includes `suggested_windows[]` |
| 422 | `invalid_phone` | Phone can't be normalised to `+91[6-9]XXXXXXXXX` |
| 422 | `unknown_card` | Card slug doesn't exist or is inactive |
| 429 | `rate_limited` | Request rate exceeded. `Retry-After` header set |
| 429 | `daily_call_limit_reached` | 10 sessions today. `detail` includes the reset time (IST midnight) |
| 502 | `upstream_error` | OpenAI or LiveKit call failed |
| 503 | `service_unavailable` | DB down, or not ready |
| 500 | `internal_error` | Unexpected. Details only in logs |

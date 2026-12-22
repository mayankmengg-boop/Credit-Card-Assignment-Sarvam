import { useState } from "react";
import { Link, NavLink, Outlet, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ApiError, adminApi, type LeadStatus } from "../../api/client";
import { Badge, Field, Loading, Pager, fmtDate, fmtDuration, fmtInr, fmtTime, fmtWindow, useLoad } from "./common";

const CARDS = ["spark", "cashback-plus", "everyday", "voyager", "signature"];
const TRANSITIONS: Record<LeadStatus, LeadStatus[]> = {
  new: ["contacted", "closed"],
  contacted: ["converted", "closed"],
  converted: [],
  closed: [],
};

export function AdminLayout() {
  return (
    <section className="admin">
      <nav className="tabs">
        <NavLink to="/admin" end>
          Dashboard
        </NavLink>
        <NavLink to="/admin/leads">Leads</NavLink>
        <NavLink to="/admin/sessions">Sessions</NavLink>
        <NavLink to="/admin/users">Users</NavLink>
      </nav>
      <Outlet />
    </section>
  );
}

/** Filters live in the URL so a filtered view can be bookmarked and survives refresh. */
function useFilters() {
  const [sp, setSp] = useSearchParams();
  const get = (k: string) => sp.get(k) ?? "";
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(sp);
    if (v) next.set(k, v);
    else next.delete(k);
    if (k !== "page") next.delete("page");
    setSp(next);
  };
  const page = Number(sp.get("page") ?? "1") || 1;
  return { get, set, page, key: sp.toString() };
}

// ---------------- dashboard (FR-ADMIN-7) ----------------

export function AdminDashboard() {
  const { data, error } = useLoad(() => adminApi.stats(), []);
  return (
    <Loading error={error}>
      {data && (
        <>
          <div className="stats">
            <div className="stat">
              <span className="stat-num">{data.sessions_today}</span>
              <span className="muted small">Calls today (IST)</span>
            </div>
            <div className="stat">
              <span className="stat-num">{data.sessions_last_7d}</span>
              <span className="muted small">Calls, last 7 days</span>
            </div>
            <div className="stat">
              <span className="stat-num">{fmtDuration(data.avg_duration_seconds_7d)}</span>
              <span className="muted small">Average call, 7 days</span>
            </div>
          </div>
          <div className="grid3">
            <CountTable title="Leads by status" counts={data.leads_by_status} link={(k) => `/admin/leads?status=${k}`} />
            <CountTable title="Leads by card" counts={data.leads_by_card} link={(k) => (k === "none" ? null : `/admin/leads?card_slug=${k}`)} />
            <CountTable title="Leads by type" counts={data.leads_by_type} link={(k) => `/admin/leads?lead_type=${k}`} />
          </div>
        </>
      )}
    </Loading>
  );
}

function CountTable({ title, counts, link }: { title: string; counts: Record<string, number>; link: (k: string) => string | null }) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  return (
    <div className="panel">
      <h3>{title}</h3>
      {entries.length === 0 ? (
        <p className="muted small">No leads yet.</p>
      ) : (
        <table>
          <tbody>
            {entries.map(([k, v]) => {
              const to = link(k);
              return (
                <tr key={k}>
                  <td>{to ? <Link to={to}>{k}</Link> : k}</td>
                  <td className="num">{v}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

// ---------------- leads (FR-ADMIN-1..3) ----------------

export function LeadsPage() {
  const f = useFilters();
  const [search, setSearch] = useState(f.get("q"));
  const { data, error } = useLoad(
    () =>
      adminApi.leads({
        page: f.page,
        status: f.get("status"),
        lead_type: f.get("lead_type"),
        card_slug: f.get("card_slug"),
        created_from: f.get("from") ? new Date(f.get("from") + "T00:00:00+05:30").toISOString() : undefined,
        created_to: f.get("to") ? new Date(f.get("to") + "T23:59:59+05:30").toISOString() : undefined,
        q: f.get("q"),
      }),
    [f.key],
  );
  return (
    <>
      <div className="filters">
        <select value={f.get("status")} onChange={(e) => f.set("status", e.target.value)} aria-label="Status">
          <option value="">Any status</option>
          {Object.keys(TRANSITIONS).map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <select value={f.get("lead_type")} onChange={(e) => f.set("lead_type", e.target.value)} aria-label="Type">
          <option value="">Any type</option>
          <option>application</option>
          <option>callback</option>
        </select>
        <select value={f.get("card_slug")} onChange={(e) => f.set("card_slug", e.target.value)} aria-label="Card">
          <option value="">Any card</option>
          {CARDS.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <label className="inline">
          From <input type="date" value={f.get("from")} onChange={(e) => f.set("from", e.target.value)} />
        </label>
        <label className="inline">
          To <input type="date" value={f.get("to")} onChange={(e) => f.set("to", e.target.value)} />
        </label>
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            f.set("q", search.trim().length >= 2 ? search.trim() : "");
          }}
        >
          <input placeholder="Name, phone or reference" value={search} onChange={(e) => setSearch(e.target.value)} />
          <button className="button">Search</button>
        </form>
      </div>
      <Loading error={error}>
        {data && (
          <>
            <table className="table">
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Created</th>
                  <th>Type</th>
                  <th>Card</th>
                  <th>Name</th>
                  <th>Phone</th>
                  <th>City</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((l) => (
                  <tr key={l.id}>
                    <td>
                      <Link to={`/admin/leads/${l.id}`}>{l.reference}</Link>
                    </td>
                    <td>{fmtDate(l.created_at)}</td>
                    <td>{l.lead_type}</td>
                    <td>{l.card_name ?? "—"}</td>
                    <td>{l.full_name}</td>
                    <td>{l.phone_e164}</td>
                    <td>{l.city}</td>
                    <td>
                      <Badge value={l.status} />
                    </td>
                  </tr>
                ))}
                {data.items.length === 0 && (
                  <tr>
                    <td colSpan={8} className="muted center">
                      No leads match.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
            <Pager page={data.page} pageSize={data.page_size} total={data.total} onPage={(p) => f.set("page", String(p))} />
          </>
        )}
      </Loading>
    </>
  );
}

export function LeadDetailPage() {
  const { id = "" } = useParams();
  const { data: lead, error, setData } = useLoad(() => adminApi.lead(id), [id]);
  const [notes, setNotes] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const save = async (body: { status?: LeadStatus; admin_notes?: string | null }) => {
    setSaving(true);
    setMsg(null);
    try {
      setData(await adminApi.updateLead(id, body));
      setMsg("Saved.");
    } catch (e) {
      setMsg(e instanceof ApiError ? (e.problem.detail ?? e.problem.title) : "Save failed.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Loading error={error}>
      {lead && (
        <div className="panel">
          <div className="row-between">
            <h2>
              {lead.reference} <Badge value={lead.status} />
            </h2>
            <Link to="/admin/leads">‹ All leads</Link>
          </div>
          <div className="kv-grid">
            <Field label="Type">{lead.lead_type}</Field>
            <Field label="Card">{lead.card_name ?? "—"}</Field>
            <Field label="Name">{lead.full_name}</Field>
            <Field label="Phone">{lead.phone_e164}</Field>
            <Field label="Email">{lead.email}</Field>
            <Field label="City">{lead.city}</Field>
            <Field label="Employment">{lead.employment_type ?? "—"}</Field>
            <Field label="Annual income (stated)">{fmtInr(lead.annual_income_inr)}</Field>
            <Field label="Callback window">{fmtWindow(lead.callback_window)}</Field>
            <Field label="Account">{lead.user_email ?? lead.user_id}</Field>
            <Field label="Created">{fmtDate(lead.created_at)}</Field>
            <Field label="Status changed">{fmtDate(lead.status_changed_at)}</Field>
          </div>
          <h3>Consent</h3>
          <p className="small">
            {lead.consent_contact ? "✔ Agreed to be contacted" : "✘ No consent"} · text {lead.consent_text_version} · captured{" "}
            {fmtDate(lead.consent_captured_at)}
          </p>
          <h3>Agent summary</h3>
          <p>{lead.summary}</p>
          <p className="small">
            {lead.session_id ? (
              lead.session_transcript_available ? (
                <Link to={`/admin/sessions/${lead.session_id}`}>View source call and transcript ›</Link>
              ) : (
                <span className="muted">Source call transcript was purged (30-day retention).</span>
              )
            ) : (
              <span className="muted">No source call.</span>
            )}
          </p>

          <h3>Update</h3>
          <div className="controls left">
            {TRANSITIONS[lead.status].length === 0 && <span className="muted small">This status is final.</span>}
            {TRANSITIONS[lead.status].map((s) => (
              <button key={s} className="button" disabled={saving} onClick={() => void save({ status: s })}>
                Mark {s}
              </button>
            ))}
          </div>
          <label>
            Notes
            <textarea
              rows={4}
              maxLength={2000}
              value={notes ?? lead.admin_notes ?? ""}
              onChange={(e) => setNotes(e.target.value)}
            />
          </label>
          <div className="controls left">
            <button
              className="button primary"
              disabled={saving || notes === null}
              onClick={() => void save({ admin_notes: notes?.trim() ? notes : null }).then(() => setNotes(null))}
            >
              Save notes
            </button>
            {msg && <span className="small">{msg}</span>}
          </div>
        </div>
      )}
    </Loading>
  );
}

// ---------------- sessions (FR-ADMIN-4, 5) ----------------

export function SessionsPage() {
  const f = useFilters();
  const { data, error } = useLoad(
    () =>
      adminApi.sessions({
        page: f.page,
        status: f.get("status"),
        user_id: f.get("user_id"),
        created_from: f.get("from") ? new Date(f.get("from") + "T00:00:00+05:30").toISOString() : undefined,
        created_to: f.get("to") ? new Date(f.get("to") + "T23:59:59+05:30").toISOString() : undefined,
      }),
    [f.key],
  );
  return (
    <>
      <div className="filters">
        <select value={f.get("status")} onChange={(e) => f.set("status", e.target.value)} aria-label="Status">
          <option value="">Any status</option>
          {["created", "active", "ended", "failed", "expired"].map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <label className="inline">
          From <input type="date" value={f.get("from")} onChange={(e) => f.set("from", e.target.value)} />
        </label>
        <label className="inline">
          To <input type="date" value={f.get("to")} onChange={(e) => f.set("to", e.target.value)} />
        </label>
        {f.get("user_id") && (
          <button className="button" onClick={() => f.set("user_id", "")}>
            Clear user filter ✕
          </button>
        )}
      </div>
      <Loading error={error}>
        {data && (
          <>
            <table className="table">
              <thead>
                <tr>
                  <th>Started</th>
                  <th>User</th>
                  <th>Status</th>
                  <th>End reason</th>
                  <th>Duration</th>
                  <th>Recommended</th>
                  <th>Leads</th>
                  <th>Transcript</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((s) => (
                  <tr key={s.id}>
                    <td>
                      <Link to={`/admin/sessions/${s.id}`}>{fmtDate(s.created_at)}</Link>
                    </td>
                    <td>
                      <Link to={`/admin/sessions?user_id=${s.user_id}`}>{s.user_email}</Link>
                    </td>
                    <td>
                      <Badge value={s.status} />
                    </td>
                    <td>{s.end_reason ?? "—"}</td>
                    <td>{fmtDuration(s.duration_seconds)}</td>
                    <td>{s.recommended_card_slug ?? "—"}</td>
                    <td className="num">{s.lead_count}</td>
                    <td>{s.transcript_purged_at ? <span className="muted">purged</span> : "kept"}</td>
                  </tr>
                ))}
                {data.items.length === 0 && (
                  <tr>
                    <td colSpan={8} className="muted center">
                      No calls match.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
            <Pager page={data.page} pageSize={data.page_size} total={data.total} onPage={(p) => f.set("page", String(p))} />
          </>
        )}
      </Loading>
    </>
  );
}

export function SessionDetailPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { data: s, error } = useLoad(() => adminApi.session(id), [id]);
  const [showTrace, setShowTrace] = useState<"all" | "tools" | "issues">("all");
  const trace =
    s?.trace.filter((e) =>
      showTrace === "all" ? true : showTrace === "tools" ? e.type.startsWith("tool_") : e.type === "error" || e.type === "guardrail",
    ) ?? [];
  return (
    <Loading error={error}>
      {s && (
        <>
          <div className="panel">
            <div className="row-between">
              <h2>
                Call <Badge value={s.status} />
              </h2>
              <button className="link" onClick={() => navigate(-1)}>
                ‹ Back
              </button>
            </div>
            <div className="kv-grid">
              <Field label="User">{s.user_email}</Field>
              <Field label="Started">{fmtDate(s.started_at ?? s.created_at)}</Field>
              <Field label="Duration">{fmtDuration(s.duration_seconds)}</Field>
              <Field label="End reason">{s.end_reason ?? "—"}</Field>
              <Field label="Recommended card">{s.recommended_card_slug ?? "—"}</Field>
              <Field label="Model / voice">
                {s.model ?? "—"} / {s.voice ?? "—"}
              </Field>
              <Field label="Prompt version">{s.prompt_version ?? "—"}</Field>
              <Field label="Tokens (audio in/out · text in/out)">
                {s.usage
                  ? `${s.usage.input_audio_tokens ?? 0}/${s.usage.output_audio_tokens ?? 0} · ${s.usage.input_text_tokens ?? 0}/${s.usage.output_text_tokens ?? 0}`
                  : "—"}
              </Field>
            </div>
            {s.leads.length > 0 && (
              <p className="small">
                Leads:{" "}
                {s.leads.map((l) => (
                  <Link key={l.id} to={`/admin/leads/${l.id}`} className="chip">
                    {l.reference} · {l.lead_type} · {l.status}
                  </Link>
                ))}
              </p>
            )}
          </div>

          {s.transcript_purged_at ? (
            <div className="panel">
              <p className="muted">
                Transcript, trace and needs profile were purged on {fmtDate(s.transcript_purged_at)} (30-day retention).
              </p>
            </div>
          ) : (
            <div className="grid2">
              <div className="panel">
                <h3>Transcript</h3>
                {s.transcript.length === 0 && <p className="muted small">No transcript.</p>}
                <ol className="transcript">
                  {s.transcript.map((t) => (
                    <li key={t.seq} className={t.speaker}>
                      <span className="muted small">
                        {t.speaker === "agent" ? "Aria" : "Caller"} · {fmtTime(t.occurred_at)}
                        {t.interrupted ? " · interrupted" : ""}
                      </span>
                      <span>{t.text}</span>
                    </li>
                  ))}
                </ol>
              </div>
              <div>
                <div className="panel">
                  <h3>Needs profile</h3>
                  {s.profile ? (
                    <div className="kv-grid">
                      {Object.entries(s.profile)
                        .filter(([k, v]) => k !== "updated_at" && v !== null)
                        .map(([k, v]) => (
                          <Field key={k} label={k.replace(/_/g, " ")}>
                            {k === "annual_income_inr" ? fmtInr(v as number) : Array.isArray(v) ? v.join(", ") : String(v)}
                          </Field>
                        ))}
                    </div>
                  ) : (
                    <p className="muted small">Nothing captured.</p>
                  )}
                </div>
                <div className="panel">
                  <div className="row-between">
                    <h3>Trace</h3>
                    <select value={showTrace} onChange={(e) => setShowTrace(e.target.value as typeof showTrace)} aria-label="Trace filter">
                      <option value="all">All events</option>
                      <option value="tools">Tool calls</option>
                      <option value="issues">Errors & guardrails</option>
                    </select>
                  </div>
                  <ol className="trace">
                    {trace.map((e) => (
                      <li key={e.seq} className={`t-${e.type}`}>
                        <span className="small">
                          <span className="muted">{fmtTime(e.occurred_at)}</span> <b>{e.type}</b> {e.name}
                          {e.latency_ms !== null ? <span className="muted"> · {e.latency_ms} ms</span> : null}
                        </span>
                        {Object.keys(e.payload).length > 0 && <pre>{JSON.stringify(e.payload, null, 1)}</pre>}
                      </li>
                    ))}
                  </ol>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </Loading>
  );
}

// ---------------- users (FR-ADMIN-6) ----------------

export function UsersPage() {
  const f = useFilters();
  const [search, setSearch] = useState(f.get("q"));
  const { data, error } = useLoad(() => adminApi.users({ page: f.page, q: f.get("q") }), [f.key]);
  return (
    <>
      <div className="filters">
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            f.set("q", search.trim().length >= 2 ? search.trim() : "");
          }}
        >
          <input placeholder="Email or name" value={search} onChange={(e) => setSearch(e.target.value)} />
          <button className="button">Search</button>
        </form>
      </div>
      <Loading error={error}>
        {data && (
          <>
            <table className="table">
              <thead>
                <tr>
                  <th>Email</th>
                  <th>Name</th>
                  <th>Sign-in</th>
                  <th>Role</th>
                  <th>Created</th>
                  <th>Last login</th>
                  <th>Calls</th>
                  <th>Leads</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((u) => (
                  <tr key={u.id}>
                    <td>{u.email}</td>
                    <td>{u.full_name}</td>
                    <td>{u.auth_providers.join(", ") || "—"}</td>
                    <td>
                      <Badge value={u.role} />
                    </td>
                    <td>{fmtDate(u.created_at)}</td>
                    <td>{fmtDate(u.last_login_at)}</td>
                    <td className="num">
                      {u.session_count > 0 ? <Link to={`/admin/sessions?user_id=${u.id}`}>{u.session_count}</Link> : 0}
                    </td>
                    <td className="num">{u.lead_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pager page={data.page} pageSize={data.page_size} total={data.total} onPage={(p) => f.set("page", String(p))} />
          </>
        )}
      </Loading>
    </>
  );
}

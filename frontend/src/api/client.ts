// Fetch wrapper for /api/v1: cookie auth, CSRF header, RFC 9457 problem+json errors (docs/api/errors.md).

export interface Problem {
  status: number;
  code: string;
  title: string;
  detail?: string;
  errors?: { field: string; message: string }[];
  [extra: string]: unknown;
}

export class ApiError extends Error {
  constructor(public readonly problem: Problem) {
    super(problem.detail ?? problem.title);
  }
  get code(): string {
    return this.problem.code;
  }
  get status(): number {
    return this.problem.status;
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`/api/v1${path}`, {
      method,
      credentials: "same-origin",
      headers: {
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(method !== "GET" ? { "X-Requested-With": "nivara-spa" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError({ status: 0, code: "network_error", title: "Network error", detail: "Could not reach the server." });
  }
  if (resp.status === 204) return undefined as T;
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new ApiError({ status: resp.status, code: "error", title: resp.statusText, ...data });
  }
  return data as T;
}

// ---- types (mirror docs/api/openapi.yaml) ----

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: "customer" | "admin";
  auth_providers: ("password" | "google")[];
  created_at: string;
  last_login_at: string | null;
}

export interface CallSessionCreated {
  session_id: string;
  room_name: string;
  livekit_url: string;
  token: string;
  token_expires_at: string;
  max_duration_seconds: number;
}

// ---- admin types ----

export interface Paged<T> {
  page: number;
  page_size: number;
  total: number;
  items: T[];
}
export type LeadStatus = "new" | "contacted" | "converted" | "closed";
export type LeadType = "application" | "callback";
export interface TimeWindow {
  start: string;
  end: string;
}
export interface Lead {
  id: string;
  reference: string;
  user_id: string;
  user_email: string | null;
  session_id: string | null;
  session_transcript_available: boolean;
  lead_type: LeadType;
  card_slug: string | null;
  card_name: string | null;
  full_name: string;
  phone_e164: string;
  email: string;
  city: string;
  employment_type: string | null;
  annual_income_inr: number | null;
  callback_window: TimeWindow | null;
  consent_contact: boolean;
  consent_text_version: string;
  consent_captured_at: string;
  summary: string;
  status: LeadStatus;
  admin_notes: string | null;
  created_at: string;
  updated_at: string;
  status_changed_at: string | null;
}
export interface AdminSessionRow {
  id: string;
  status: string;
  end_reason: string | null;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  duration_seconds: number | null;
  recommended_card_slug: string | null;
  user_id: string;
  user_email: string;
  lead_count: number;
  transcript_purged_at: string | null;
}
export interface TranscriptTurn {
  seq: number;
  speaker: "user" | "agent";
  text: string;
  interrupted: boolean;
  occurred_at: string;
}
export interface TraceEvent {
  seq: number;
  type: string;
  name: string | null;
  payload: Record<string, unknown>;
  latency_ms: number | null;
  occurred_at: string;
}
export interface AdminSessionDetail extends AdminSessionRow {
  model: string | null;
  voice: string | null;
  prompt_version: string | null;
  usage: Record<string, number> | null;
  profile: Record<string, unknown> | null;
  transcript: TranscriptTurn[];
  trace: TraceEvent[];
  leads: { id: string; reference: string; status: LeadStatus; lead_type: LeadType | null }[];
}
export interface AdminUserRow extends User {
  session_count: number;
  lead_count: number;
}
export interface AdminStats {
  sessions_today: number;
  sessions_last_7d: number;
  avg_duration_seconds_7d: number | null;
  leads_by_status: Record<string, number>;
  leads_by_card: Record<string, number>;
  leads_by_type: Record<string, number>;
}

function qs(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  const s = sp.toString();
  return s ? `?${s}` : "";
}

// ---- endpoints ----

export const api = {
  me: () => request<User>("GET", "/me"),
  register: (email: string, full_name: string, password: string) =>
    request<User>("POST", "/auth/register", { email, full_name, password }),
  login: (email: string, password: string) => request<User>("POST", "/auth/login", { email, password }),
  logout: () => request<void>("POST", "/auth/logout"),
  providers: () => request<{ password: boolean; google: boolean }>("GET", "/auth/providers"),
  startCall: () => request<CallSessionCreated>("POST", "/call-sessions"),
  endCall: (sessionId: string) => request<unknown>("POST", `/call-sessions/${sessionId}/end`),
};

export const adminApi = {
  stats: () => request<AdminStats>("GET", "/admin/stats"),
  leads: (p: Record<string, string | number | undefined>) => request<Paged<Lead>>("GET", `/admin/leads${qs(p)}`),
  lead: (id: string) => request<Lead>("GET", `/admin/leads/${id}`),
  updateLead: (id: string, body: { status?: LeadStatus; admin_notes?: string | null }) =>
    request<Lead>("PATCH", `/admin/leads/${id}`, body),
  sessions: (p: Record<string, string | number | undefined>) =>
    request<Paged<AdminSessionRow>>("GET", `/admin/sessions${qs(p)}`),
  session: (id: string) => request<AdminSessionDetail>("GET", `/admin/sessions/${id}`),
  users: (p: Record<string, string | number | undefined>) => request<Paged<AdminUserRow>>("GET", `/admin/users${qs(p)}`),
};

import { useEffect, useState, type DependencyList, type ReactNode } from "react";
import { ApiError } from "../../api/client";

const IST: Intl.DateTimeFormatOptions = { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" };

export const fmtDate = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("en-IN", IST) + " IST" : "—";
export const fmtTime = (iso: string) =>
  new Date(iso).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit" });
export const fmtInr = (n: number | null | undefined) =>
  n === null || n === undefined ? "—" : "₹" + n.toLocaleString("en-IN");
export const fmtDuration = (s: number | null | undefined) =>
  s === null || s === undefined ? "—" : `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s`;
export const fmtWindow = (w: { start: string; end: string } | null) =>
  w
    ? `${fmtDate(w.start)} – ${new Date(w.end).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" })}`
    : "—";

/** Load data whenever deps change; exposes a reload for after mutations. */
export function useLoad<T>(load: () => Promise<T>, deps: DependencyList) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    setError(null);
    load()
      .then((d) => alive && setData(d))
      .catch((e: unknown) => alive && setError(e instanceof ApiError ? (e.problem.detail ?? e.problem.title) : String(e)));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, error, reload: () => setTick((t) => t + 1), setData };
}

export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="pager">
      <button className="button" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        ‹ Prev
      </button>
      <span className="muted small">
        Page {page} of {pages} · {total} total
      </span>
      <button className="button" disabled={page >= pages} onClick={() => onPage(page + 1)}>
        Next ›
      </button>
    </div>
  );
}

export function Badge({ value }: { value: string | null | undefined }) {
  return <span className={`badge badge-${value ?? "none"}`}>{value ?? "—"}</span>;
}

export function Loading({ error, children }: { error: string | null; children: ReactNode }) {
  if (error) return <p className="error">{error}</p>;
  return <>{children}</>;
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="kv">
      <span className="muted small">{label}</span>
      <span>{children}</span>
    </div>
  );
}

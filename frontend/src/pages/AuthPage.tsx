import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import { useAuth } from "../auth/AuthContext";

export function AuthPage({ mode }: { mode: "login" | "signup" }) {
  const { user, login, register } = useAuth();
  const navigate = useNavigate();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "/call";
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [googleEnabled, setGoogleEnabled] = useState(false);
  const oauthError = useSearchParams()[0].get("error");

  useEffect(() => {
    api
      .providers()
      .then((p) => setGoogleEnabled(p.google))
      .catch(() => setGoogleEnabled(false));
  }, []);

  if (user) return <Navigate to={from} replace />;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setFieldErrors({});
    try {
      if (mode === "signup") await register(email, fullName, password);
      else await login(email, password);
      navigate(from, { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.problem.detail ?? err.problem.title);
        setFieldErrors(Object.fromEntries((err.problem.errors ?? []).map((f) => [f.field, f.message])));
      } else setError("Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  const isSignup = mode === "signup";
  return (
    <section className="card narrow">
      <h1>{isSignup ? "Create your account" : "Sign in"}</h1>
      {oauthError && (
        <p className="error" role="alert">
          {oauthError === "oauth_unavailable"
            ? "Google sign-in isn't set up on this server. Use email and password instead."
            : "Google sign-in didn't complete. Please try again."}
        </p>
      )}
      {googleEnabled && (
        <>
          <a className="button google" href={`/api/v1/auth/google/login?next=${encodeURIComponent(from)}`}>
            <span aria-hidden="true">G</span> Continue with Google
          </a>
          <p className="divider muted small">or with email</p>
        </>
      )}
      <form onSubmit={onSubmit} noValidate>
        {isSignup && (
          <label>
            Full name
            <input value={fullName} onChange={(e) => setFullName(e.target.value)} autoComplete="name" required />
            {fieldErrors.full_name && <span className="field-error">{fieldErrors.full_name}</span>}
          </label>
        )}
        <label>
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
          {fieldErrors.email && <span className="field-error">{fieldErrors.email}</span>}
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={isSignup ? "new-password" : "current-password"}
            required
          />
          {isSignup && <span className="hint">At least 8 characters, with a letter and a digit.</span>}
          {fieldErrors.password && <span className="field-error">{fieldErrors.password}</span>}
        </label>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button className="button primary" type="submit" disabled={busy}>
          {busy ? "Please wait…" : isSignup ? "Create account" : "Sign in"}
        </button>
      </form>
      {isSignup && (
        <p className="muted small">
          By continuing you agree that calls with our AI assistant are transcribed as text and kept for 30 days for
          quality. No audio is recorded.
        </p>
      )}
      <p className="muted">
        {isSignup ? (
          <>
            Have an account? <Link to="/login">Sign in</Link>
          </>
        ) : (
          <>
            New here? <Link to="/signup">Create an account</Link>
          </>
        )}
      </p>
    </section>
  );
}

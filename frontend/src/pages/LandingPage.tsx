import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";

export function LandingPage() {
  const { user } = useAuth();
  return (
    <section className="card hero">
      <h1>Find the right credit card, just by talking.</h1>
      <p>
        Aria is Nivara Bank's AI card advisor. Tell her how you spend and what matters to you, and she'll explain
        which card fits, what it costs, and how to apply or book a callback.
      </p>
      <Link className="button primary" to={user ? "/call" : "/signup"}>
        {user ? "Talk to an advisor" : "Create an account to start"}
      </Link>
      {!user && (
        <p className="muted">
          Already have an account? <Link to="/login">Sign in</Link>
        </p>
      )}
    </section>
  );
}

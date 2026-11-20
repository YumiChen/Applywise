"use client";

/**
 * The token arrives in the URL fragment (never sent to servers or logged), and is consumed only
 * when the user presses the button — so email link scanners that prefetch URLs can't burn it.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";

type State = { kind: "loading" } | { kind: "ready"; token: string } | { kind: "missing" };

export function VerifyClient() {
  const router = useRouter();
  const [state, setState] = useState<State>({ kind: "loading" });
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const token = new URLSearchParams(window.location.hash.slice(1)).get("token");
    // Remove the token from the address bar and history.
    window.history.replaceState(null, "", window.location.pathname);
    // Effects can run twice (React Strict Mode in development): the second run finds the
    // fragment already cleared and must not overwrite the token read by the first.
    setState((s) => (token ? { kind: "ready", token } : s.kind === "loading" ? { kind: "missing" } : s));
  }, []);

  async function signIn(token: string) {
    setPending(true);
    setError(null);
    try {
      await api("/auth/verify", { method: "POST", body: { token } });
      router.replace("/dashboard");
      router.refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Please try again.");
      setPending(false);
    }
  }

  if (state.kind === "loading") {
    return <div className="skeleton" style={{ height: 96 }} aria-label="Loading" />;
  }

  if (state.kind === "missing") {
    return (
      <div className="stack">
        <h1>Link incomplete</h1>
        <p className="muted">
          This sign-in link is missing its token. Open the full link from your email, or request a
          new one.
        </p>
        <Link className="btn btn--primary focus-ring" href="/login">
          Request a new link
        </Link>
      </div>
    );
  }

  return (
    <div className="stack">
      <h1>Finish signing in</h1>
      <p className="muted">Confirm to sign in on this device.</p>
      {error && (
        <div className="stack">
          <p className="alert alert--error" role="alert">
            {error}
          </p>
          <Link className="btn focus-ring" href="/login">
            Request a new link
          </Link>
        </div>
      )}
      {!error && (
        <Button variant="primary" block autoFocus isDisabled={pending} disabledReason="Signing you in." onPress={() => signIn(state.token)}>
          {pending ? "Signing in…" : "Sign in to ApplyWise"}
        </Button>
      )}
    </div>
  );
}

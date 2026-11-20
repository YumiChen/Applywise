"use client";

import { useRef, useState } from "react";
import { Form } from "react-aria-components";

import { Button, TextField } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";

export function LoginForm() {
  const [email, setEmail] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await api("/auth/magic-link", { method: "POST", body: { email } });
      setSentTo(email);
      // Move focus to the confirmation so screen-reader users hear the state change.
      requestAnimationFrame(() => headingRef.current?.focus());
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 429
          ? "Too many sign-in requests. Please wait a while and try again."
          : err instanceof ApiError
            ? err.message
            : "Something went wrong. Please try again.",
      );
    } finally {
      setPending(false);
    }
  }

  if (sentTo) {
    return (
      <div className="stack" aria-live="polite">
        <h1 ref={headingRef} tabIndex={-1}>
          Check your email
        </h1>
        <p className="muted">
          If <strong>{sentTo}</strong> can sign in, we&apos;ve sent a link to it. The link expires
          shortly and works once.
        </p>
        <Button onPress={() => setSentTo(null)}>Use a different email</Button>
      </div>
    );
  }

  return (
    <>
      <h1>Sign in</h1>
      <p className="muted">
        Enter your email and we&apos;ll send you a one-time sign-in link. New here? The same link
        creates your account.
      </p>
      <Form onSubmit={onSubmit} validationBehavior="native">
        <TextField
          label="Email address"
          name="email"
          type="email"
          autoComplete="email"
          isRequired
          autoFocus
          value={email}
          onChange={setEmail}
        />
        {error && (
          <p className="alert alert--error" role="alert">
            {error}
          </p>
        )}
        <Button type="submit" variant="primary" block isDisabled={pending} disabledReason="Sending your sign-in link.">
          {pending ? "Sending…" : "Email me a sign-in link"}
        </Button>
      </Form>
    </>
  );
}

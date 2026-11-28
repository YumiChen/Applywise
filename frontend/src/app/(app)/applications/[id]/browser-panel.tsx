"use client";

/**
 * Filling in the employer's form in a cloud browser: the AI's progress, Live View, and the
 * controls (take control / hand back / mark as filled / close). The AI submits only when the
 * user turned on automatic submission in Settings, and only a complete form.
 *
 * The Live View address is a credential (anyone holding it can use the browser). It is fetched
 * from the backend on demand, kept only in this component's state, and never logged or stored.
 */

import { useEffect, useState } from "react";
import {
  Button as AriaButton,
  Disclosure,
  DisclosurePanel,
  Heading,
} from "react-aria-components";

import Link from "next/link";
import { useRouter } from "next/navigation";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { TextAreaField } from "@/components/fields";
import { Button } from "@/components/ui";
import { BROWSER_END_REASONS, CONTROL_LABELS } from "@/lib/application-labels";
import { ApiError, api } from "@/lib/api-client";
import { formatDateTime } from "@/lib/job-labels";
import type { Application, BrowserSession, LiveView } from "@/lib/types";

type Act = (name: string, path: string, body?: unknown, success?: string) => Promise<boolean>;

const BUSY = "Another change to this application is being saved.";

export function BrowserPanel({ app, busy, act }: { app: Application; busy: string | null; act: Act }) {
  const session = app.browser?.status === "active" ? app.browser : null;
  if (!session) return <StartPanel app={app} busy={busy} act={act} />;
  return <ActivePanel app={app} session={session} busy={busy} act={act} />;
}

function StartPanel({ app, busy, act }: { app: Application; busy: string | null; act: Act }) {
  const last = app.browser;
  if (!app.browser_automation_enabled) {
    return (
      <div className="alert alert--success" role="status">
        Your tailored resume is approved. Automatic form filling isn&apos;t set up on this server,
        so apply on the employer&apos;s site yourself
        {app.job.job_url ? " (see “Original listing” above)" : ""}.
      </div>
    );
  }
  return (
    <section className="section-card stack" aria-labelledby="fill-h" style={{ gap: "0.75rem" }}>
      <h2 id="fill-h" style={{ margin: 0 }}>Fill in the application</h2>
      {last && (
        <div className={`alert ${last.error ? "alert--warning" : "alert--info"}`} role="status">
          The last browser session closed: {BROWSER_END_REASONS[last.end_reason ?? ""] ?? "it ended"}.
          {last.error && <> {last.error}</>} The form isn&apos;t kept once the browser closes; start
          again to fill it in.
        </div>
      )}
      <p style={{ margin: 0 }}>
        An AI agent opens the employer&apos;s site in a cloud browser and fills in the form from
        your profile, saved answers and this tailored resume.{" "}
        {app.auto_submit_applications ? (
          <>
            <strong>It submits the application once it&apos;s complete</strong>, as your{" "}
            <Link href="/settings">settings</Link> allow; if anything required is missing, it stops
            for you instead.
          </>
        ) : (
          <>
            <strong>It never submits</strong> — it stops before the last step so you can check
            everything.
          </>
        )}{" "}
        You can watch it live and take control at any time.
      </p>
      <p style={{ margin: 0 }}>
        Where the form asks for a resume, the AI uploads your tailored resume as a PDF (
        <a href={`/api/v1/applications/${app.id}/resume.pdf`} download>
          download it
        </a>
        ).{" "}
        {app.fill_cover_letters
          ? `If the form has a cover letter field, a letter is written from your tailored resume${app.review_cover_letters ? " for you to review first" : ""}.`
          : "Cover letter fields are left empty (see Settings)."}{" "}
        If the job turns out to be
        closed, the browser closes and the application moves to Closed.
      </p>
      <p className="meta" style={{ margin: 0 }}>
        Your contact details, saved answers (never your voluntary self-identification answers),
        tailored resume and any cover letter are sent to Browser Use, the hosted browser service.
        The uploaded files are deleted when the browser closes.
      </p>
      <div>
        <Button
          variant="primary"
          isDisabled={busy !== null || !app.job.job_url}
          disabledReason={!app.job.job_url ? "This listing has no link to the employer's site." : BUSY}
          onPress={() => void act("browser-start", "/browser/start", undefined, "Opening a browser")}
        >
          {busy === "browser-start" ? "Starting…" : "Fill in with AI"}
        </Button>
      </div>
    </section>
  );
}

function statusText(app: Application, s: BrowserSession): { title: string; body?: string } {
  switch (s.control) {
    case "resuming":
      return s.run_count === 0
        ? { title: "Opening a browser…", body: "The AI starts on the employer's site in a moment." }
        : { title: "Handing back to the AI…" };
    case "ai":
      return { title: "The AI is filling in the form.", body: "Watch below, or take control at any time." };
    case "user":
      if (s.outcome === "needs_sign_in")
        return {
          title: "You're in control: sign in to the employer's site.",
          body:
            "Sign in or create your account in the browser below (and enter any verification code), then hand back. The AI carries on with the application from there.",
        };
      return {
        title: "You're in control.",
        body: "Use the browser below. The AI won't do anything until you hand back.",
      };
    case "waiting":
      if (s.error) return { title: "The AI stopped.", body: s.error };
      if (s.outcome === "needs_sign_in")
        return {
          title: "Action needed: sign in to the employer's site.",
          body: `${s.message ? `${s.message} ` : ""}The AI never signs in or creates accounts for you. Take control, sign in or sign up in the browser below, then hand back to the AI to finish the form.`,
        };
      if (s.outcome === "needs_cover_letter") {
        const cl = app.cover_letter;
        return {
          title: "The form asks for a cover letter.",
          body:
            cl?.status === "review"
              ? "Review the cover letter below. The AI continues once you approve it."
              : cl?.status === "failed"
                ? "Write or fix the cover letter below, then approve it. The AI continues with it."
                : "Writing one now. The AI continues with it once it's ready.",
        };
      }
      if (app.status === "form_filled")
        return {
          title: "The form is filled in — not submitted.",
          body: s.message ?? "Check it in the browser below. You can take control to change anything.",
        };
      return {
        title:
          s.outcome === "needs_user"
            ? "The AI needs you to do something."
            : s.outcome === "no_form"
              ? "The AI couldn't find the application form."
              : s.outcome === "blocked"
                ? "The AI couldn't use the page."
                : "The AI stopped.",
        body: s.message ?? undefined,
      };
  }
}

function ActivePanel({
  app,
  session: s,
  busy,
  act,
}: {
  app: Application;
  session: BrowserSession;
  busy: string | null;
  act: Act;
}) {
  const [note, setNote] = useState("");
  const [confirmStop, setConfirmStop] = useState(false);
  const control = CONTROL_LABELS[s.control];
  const text = statusText(app, s);
  const canHandBack = s.control === "user" || s.control === "waiting";
  const canMarkFilled = canHandBack && app.status === "filling";
  const working = s.control === "ai" || s.control === "resuming";
  const needsSignIn = s.control === "waiting" && !s.error && s.outcome === "needs_sign_in";

  return (
    <section className="section-card stack" aria-labelledby="fill-h" style={{ gap: "0.75rem" }}>
      <div className="row">
        <h2 id="fill-h" style={{ margin: 0 }}>Application form</h2>
        <span className={`badge${control.tone ? ` badge--${control.tone}` : ""}`}>{control.label}</span>
        <span className="spacer" />
        <Button size="sm" variant="danger" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => setConfirmStop(true)}>
          Close browser
        </Button>
      </div>

      <div
        className={`alert ${s.control === "waiting" && (s.error || s.outcome !== "form_filled") ? "alert--warning" : "alert--info"}`}
        role="status"
        aria-live="polite"
      >
        <strong>{text.title}</strong>
        {text.body && <> {text.body}</>}
        {working && <div className="skeleton" style={{ height: 6, marginTop: 10 }} />}
      </div>

      <div className="row">
        {s.control !== "user" && (
          <Button
            variant={working || needsSignIn ? "primary" : undefined}
            size="sm"
            isDisabled={busy !== null}
            disabledReason={BUSY}
            onPress={() => void act("take-control", "/browser/take-control", undefined, "You're in control")}
          >
            {busy === "take-control" ? "Taking control…" : needsSignIn ? "Take control to sign in" : "Take control"}
          </Button>
        )}
        {canMarkFilled && (
          <Button size="sm" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => void act("mark-filled", "/browser/mark-filled", undefined, "Marked as filled in")}>
            Mark form as filled in
          </Button>
        )}
      </div>

      {canHandBack && (
        <form
          className="stack hand-back"
          style={{ gap: "0.5rem" }}
          onSubmit={async (e) => {
            e.preventDefault();
            if (await act("hand-back", "/browser/hand-back", { note: note.trim() || null }, "Handed back to the AI"))
              setNote("");
          }}
        >
          <TextAreaField
            label="Note for the AI (optional)"
            description="E.g. “I signed in — continue from the second page.” The AI keeps what you changed."
            value={note}
            onChange={setNote}
            rows={2}
          />
          <div>
            <Button type="submit" size="sm" isDisabled={busy !== null || note.length > 1000} disabledReason={note.length > 1000 ? "Keep the note under 1000 characters." : BUSY}>
              {busy === "hand-back" ? "Handing back…" : "Hand back to AI"}
            </Button>
          </div>
        </form>
      )}

      {s.files.length > 0 && (
        <p className="meta" style={{ margin: 0 }}>
          Files the AI can upload:{" "}
          {s.files.map((f, i) => (
            <span key={f.kind}>
              {i > 0 && " · "}
              {f.kind === "resume" ? "your tailored resume" : "your cover letter"} as “{f.name}” (
              <a
                href={`/api/v1/applications/${app.id}/${f.kind === "resume" ? "resume" : "cover-letter"}.pdf`}
                download
              >
                download
              </a>
              )
            </span>
          ))}
        </p>
      )}

      <LiveViewFrame appId={app.id} available={s.live_view_available} interactive={s.control === "user"} />

      <p className="meta" style={{ margin: 0 }}>
        {s.live_until && !working && <>The browser closes if idle after {formatDateTime(s.live_until)}. </>}
        {s.cost_usd > 0 && (
          <>
            Cost so far: ${s.cost_usd.toFixed(2)} (AI ${s.agent_cost_usd.toFixed(2)} · browser time $
            {s.browser_cost_usd.toFixed(2)} · proxy ${s.proxy_cost_usd.toFixed(2)}). Browser time keeps
            adding up while the browser is open.
          </>
        )}
      </p>

      {s.unanswered_questions.length > 0 && (
        <div className="stack" style={{ gap: "0.25rem" }}>
          <h3 style={{ margin: 0, fontSize: "1rem" }}>Questions the AI left for you</h3>
          <p className="meta" style={{ margin: 0 }}>
            Take control and answer these in the browser. The AI doesn&apos;t guess answers.
          </p>
          <ul className="unanswered">
            {s.unanswered_questions.map((q, i) => (
              <li key={`${q.label}-${i}`}>
                {q.label}
                {q.required && <span className="badge badge--warning" style={{ marginLeft: 6 }}>Required</span>}
                {q.options.length > 0 && <span className="meta"> · {q.options.join(" / ")}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {s.filled_fields.length > 0 && (
        <Disclosure>
          <Heading level={3} style={{ margin: 0, fontSize: "1rem" }}>
            <AriaButton slot="trigger" className="disclosure-trigger">
              <span aria-hidden="true">▸</span> Fields the AI filled ({s.filled_fields.length})
            </AriaButton>
          </Heading>
          <DisclosurePanel>
            <ul className="meta">
              {s.filled_fields.map((f, i) => (
                <li key={`${f}-${i}`}>{f}</li>
              ))}
            </ul>
          </DisclosurePanel>
        </Disclosure>
      )}

      <ConfirmDialog
        isOpen={confirmStop}
        onOpenChange={setConfirmStop}
        title="Close the browser?"
        message="The AI stops and the cloud browser closes. Anything filled in on the employer's site that wasn't submitted is lost; you can start again later."
        confirmLabel="Close browser"
        tone="danger"
        pending={busy !== null}
        onConfirm={async () => {
          if (await act("browser-stop", "/browser/stop", undefined, "Browser closed")) setConfirmStop(false);
        }}
      />
    </section>
  );
}

function LiveViewFrame({ appId, available, interactive }: { appId: string; available: boolean; interactive: boolean }) {
  const [view, setView] = useState<LiveView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const router = useRouter();

  useEffect(() => {
    if (!available) return;
    let cancelled = false;
    api<LiveView>(`/applications/${appId}/browser/live-view`, { method: "POST" })
      .then((v) => {
        if (!cancelled) {
          setView(v);
          setError(null);
        }
      })
      .catch((e) => {
        if (cancelled) return;
        // The provider closed the browser: the session has ended, show that instead.
        if (e instanceof ApiError && e.code === "browser_stopped") router.refresh();
        else setError(e instanceof ApiError ? e.message : "Couldn't open the live view.");
      });
    return () => {
      cancelled = true;
    };
  }, [appId, available, router]);

  if (!available || (!view && !error)) {
    return (
      <div className="live-view live-view--empty" aria-busy="true">
        <span className="meta">The live view appears when the browser is ready…</span>
      </div>
    );
  }
  if (error || !view) return <p className="alert alert--warning">{error}</p>;
  return (
    <div className="stack" style={{ gap: "0.25rem" }}>
      <div className={`live-view${interactive ? " live-view--interactive" : ""}`}>
        <iframe
          src={view.url}
          title={interactive ? "Application browser (you're in control)" : "Live view of the application browser (view only)"}
          allow="autoplay"
          referrerPolicy="no-referrer"
          inert={!interactive}
        />
      </div>
      <p className="meta" style={{ margin: 0 }}>
        {interactive
          ? "You can click and type in the browser above."
          : "View only. Take control to use the browser yourself."}
      </p>
    </div>
  );
}

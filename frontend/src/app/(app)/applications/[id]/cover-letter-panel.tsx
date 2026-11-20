"use client";

/**
 * The cover letter the employer's form asked for: written by AI from the tailored resume (or
 * by the user if AI isn't available), reviewed if the user's setting asks for it, then used by
 * the browser agent (pasted as text, or uploaded as a PDF).
 */

import Link from "next/link";
import { useState } from "react";

import { TextAreaField } from "@/components/fields";
import { Button } from "@/components/ui";
import type { Application, CoverLetter } from "@/lib/types";

type Act = (name: string, path: string, body?: unknown, success?: string) => Promise<boolean>;

const BUSY = "Another change to this application is being saved.";
const MIN_CHARS = 100;

const STATUS: Record<CoverLetter["status"], { label: string; tone: string }> = {
  generating: { label: "Writing…", tone: "info" },
  review: { label: "Waiting for your review", tone: "warning" },
  approved: { label: "Approved", tone: "" },
  failed: { label: "Needs writing", tone: "warning" },
};

export function CoverLetterPanel({ app, busy, act }: { app: Application; busy: string | null; act: Act }) {
  const letter = app.cover_letter;
  if (!letter) return null;
  // Remount the editor when the server's letter changes (a new draft replaces local edits).
  return <Panel key={`${letter.status}:${letter.text ?? ""}`} app={app} letter={letter} busy={busy} act={act} />;
}

function Panel({ app, letter, busy, act }: { app: Application; letter: CoverLetter; busy: string | null; act: Act }) {
  const [text, setText] = useState(letter.text ?? "");
  const status = STATUS[letter.status];
  const waitingForAgent = app.browser?.status === "active" && app.browser.outcome === "needs_cover_letter";
  const editable = letter.status === "review" || letter.status === "failed";
  const tooShort = text.trim().length < MIN_CHARS;

  return (
    <section className="section-card stack" aria-labelledby="cover-h" style={{ gap: "0.75rem" }}>
      <div className="row">
        <h2 id="cover-h" style={{ margin: 0 }}>Cover letter</h2>
        <span className={`badge${status.tone ? ` badge--${status.tone}` : ""}`}>{status.label}</span>
        <span className="spacer" />
        {letter.text && (
          <a className="btn btn--sm focus-ring" href={`/api/v1/applications/${app.id}/cover-letter.pdf`} download>
            Download PDF
          </a>
        )}
      </div>

      {app.review_cover_letters && (letter.status === "generating" || letter.status === "review") && (
        <div className="alert alert--info" role="note">
          You review AI-written cover letters before they&apos;re used. To let the AI use them right
          away, turn off “Review cover letters” in <Link href="/settings">Settings</Link>.
        </div>
      )}

      {letter.status === "generating" && (
        <div className="alert alert--info" role="status" aria-live="polite">
          The employer&apos;s form asks for a cover letter. Writing one from your tailored resume and
          the job posting…
          <div className="skeleton" style={{ height: 6, marginTop: 10 }} />
        </div>
      )}

      {letter.error && editable && (
        <div className="alert alert--warning" role="status">
          {letter.error}
        </div>
      )}

      {editable && (
        <>
          <TextAreaField
            label="Cover letter"
            description={
              waitingForAgent
                ? "Edit anything you like. Once you approve it, the AI puts it in the form and continues."
                : "Edit anything you like, then approve it. It's used when a form asks for a cover letter."
            }
            value={text}
            onChange={setText}
            rows={14}
          />
          <div className="row">
            <Button
              variant="primary"
              size="sm"
              isDisabled={busy !== null || tooShort || text.length > 8000}
              disabledReason={
                tooShort
                  ? `Write at least ${MIN_CHARS} characters.`
                  : text.length > 8000
                    ? "Keep the cover letter under 8,000 characters."
                    : BUSY
              }
              onPress={() =>
                void act(
                  "cover-approve",
                  "/cover-letter/approve",
                  { text },
                  waitingForAgent ? "Cover letter approved; the AI continues" : "Cover letter approved",
                )
              }
            >
              {busy === "cover-approve" ? "Approving…" : waitingForAgent ? "Approve and continue" : "Approve"}
            </Button>
            {app.ai_cover_letters_enabled && (
              <Button
                size="sm"
                isDisabled={busy !== null}
                disabledReason={BUSY}
                onPress={() => void act("cover-regen", "/cover-letter/regenerate", undefined, "Writing a new cover letter")}
              >
                Write again with AI
              </Button>
            )}
          </div>
        </>
      )}

      {letter.status === "approved" && letter.text && (
        <>
          <p className="meta" style={{ margin: 0 }}>
            {waitingForAgent
              ? "Approved. The AI is putting it in the form."
              : "Approved. The AI uses it whenever this application's form asks for a cover letter."}
          </p>
          <div className="cover-letter-text">{letter.text}</div>
          {app.ai_cover_letters_enabled && (
            <div>
              <Button
                size="sm"
                isDisabled={busy !== null}
                disabledReason={BUSY}
                onPress={() => void act("cover-regen", "/cover-letter/regenerate", undefined, "Writing a new cover letter")}
              >
                Write a new one
              </Button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

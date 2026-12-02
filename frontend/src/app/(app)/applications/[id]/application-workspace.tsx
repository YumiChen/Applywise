"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Button as AriaButton,
  Disclosure,
  DisclosurePanel,
  Heading,
  Tab,
  TabList,
  TabPanel,
  Tabs,
} from "react-aria-components";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Checkbox } from "@/components/fields";
import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import {
  CANCEL_REASONS,
  STATUS_LABELS,
  describeEvent,
  eventActor,
  isTailoring,
  statusBadgeClass,
} from "@/lib/application-labels";
import { ApiError, api } from "@/lib/api-client";
import { formatDateTime } from "@/lib/job-labels";
import { diffLines, renderResumeText } from "@/lib/resume-text";
import type { Application, JobEvent } from "@/lib/types";

import { ResumeEditor } from "../../profile/resumes/[id]/resume-editor";
import { BrowserPanel } from "./browser-panel";
import { CoverLetterPanel } from "./cover-letter-panel";

const BUSY = "Another change to this application is being saved.";

export function ApplicationWorkspace({ app, events }: { app: Application; events: JobEvent[] }) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  // The confirmation applies to one version of the tailored resume only.
  const [ackFor, setAckFor] = useState<string | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [confirmSubmitted, setConfirmSubmitted] = useState(false);
  const tailoring = isTailoring(app.status);
  const resume = app.tailored_resume;
  const resumeKey = resume ? `${resume.id}:${resume.updated_at}` : null;
  const ack = ackFor !== null && ackFor === resumeKey;
  const setAck = (v: boolean) => setAckFor(v ? resumeKey : null);
  const changes = useMemo(() => {
    const completed = [...events].reverse().find((e) => e.event_type === "tailoring.completed");
    return (completed?.data.changes as string[] | undefined) ?? [];
  }, [events]);

  // Live updates: the server pushes each new history event (tailoring finished, the AI's
  // progress in the browser, …); the page re-renders from fresh data. EventSource reconnects
  // on its own and resumes after the last event it saw.
  const lastEventId = useRef(events.length ? events[events.length - 1].id : 0);
  const closed = app.status === "cancelled";
  useEffect(() => {
    if (closed) return;
    const source = new EventSource(`/api/v1/applications/${app.id}/stream?after=${lastEventId.current}`);
    let timer: ReturnType<typeof setTimeout> | undefined;
    source.addEventListener("job_event", (e) => {
      lastEventId.current = Number((e as MessageEvent).lastEventId) || lastEventId.current;
      clearTimeout(timer);
      timer = setTimeout(() => router.refresh(), 200);
    });
    return () => {
      clearTimeout(timer);
      source.close();
    };
  }, [app.id, closed, router]);

  async function act(name: string, path: string, body?: unknown, success?: string): Promise<boolean> {
    setBusy(name);
    try {
      await api<Application>(`/applications/${app.id}${path}`, { method: "POST", body });
      if (success) toast(success);
      router.refresh();
      return true;
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Something went wrong. Try again.", "error");
      if (e instanceof ApiError && e.code === "warnings_unacknowledged") router.refresh();
      return false;
    } finally {
      setBusy(null);
    }
  }

  async function restart() {
    setBusy("restart");
    try {
      const next = await api<Application>("/applications", { method: "POST", body: { job_id: app.job.id } });
      router.push(`/applications/${next.id}`);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Couldn't start again.", "error");
    } finally {
      setBusy(null);
    }
  }

  const approve = () =>
    act("approve", "/resume/approve", { acknowledge_warnings: ack }, "Tailored resume approved");

  return (
    <div className="stack">
      <header className="stack" style={{ gap: "0.4rem" }}>
        <div className="row">
          <h1 style={{ margin: 0 }}>{app.job.title}</h1>
          <span className={statusBadgeClass(app.status)}>{STATUS_LABELS[app.status].label}</span>
        </div>
        <div className="row meta">
          <span>{[app.job.company, app.job.location].filter(Boolean).join(" · ") || "Company not stated"}</span>
          {app.job.job_url && (
            <a href={app.job.job_url} target="_blank" rel="noopener noreferrer nofollow">
              Original listing<span className="visually-hidden"> (opens in a new tab)</span> ↗
            </a>
          )}
        </div>
      </header>

      <Steps app={app} />
      {CAN_MARK_SUBMITTED.has(app.status) && (
        <div className={`row${app.status === "form_filled" ? " alert alert--info" : ""}`} style={{ margin: 0 }}>
          <span className={app.status === "form_filled" ? undefined : "meta"}>
            {app.status === "form_filled"
              ? "The form is filled in. Once you've reviewed and submitted it in the browser, mark it as submitted."
              : "Already submitted this application yourself, in the browser or on the employer's site?"}
          </span>
          <Button
            size="sm"
            variant={app.status === "form_filled" ? "primary" : "default"}
            isDisabled={busy !== null}
            disabledReason={BUSY}
            onPress={() => setConfirmSubmitted(true)}
          >
            Mark as submitted
          </Button>
        </div>
      )}

      {/* ----------------------------- Status-specific panel ----------------------------- */}
      {tailoring && (
        <div className="alert alert--info" role="status" aria-live="polite">
          <strong>Tailoring your resume to this job…</strong> This usually takes under a minute.
          You can leave this page and come back.
          <div className="skeleton" style={{ height: 8, marginTop: 10 }} />
        </div>
      )}
      {app.status === "tailoring_failed" && (
        <div className="alert alert--warning" role="alert">
          <p style={{ marginTop: 0 }}>{app.error ?? "Tailoring failed."}</p>
          <div className="row">
            {app.ai_tailoring_enabled && (
              <Button size="sm" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => void act("ai", "/tailor", { mode: "ai" })}>
                Try again
              </Button>
            )}
            <Button size="sm" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => void act("manual", "/tailor", { mode: "manual" })}>
              Tailor it myself
            </Button>
          </div>
        </div>
      )}
      {app.status === "resume_review" && (
        <div className="alert alert--info">
          <strong>Review your tailored resume.</strong> Check what changed against your approved
          resume, edit anything you like, then approve it. Only facts from your resume are used.
          {resume?.generated_by?.startsWith("llm:") && " The changes were drafted by AI."}
        </div>
      )}
      {(app.status === "ready" || app.status === "filling" || app.status === "form_filled") && (
        <BrowserPanel app={app} busy={busy} act={act} />
      )}
      {(app.status === "ready" || app.status === "filling" || app.status === "form_filled") && (
        <CoverLetterPanel app={app} busy={busy} act={act} />
      )}
      {app.status === "submitted" && (
        <div className="alert alert--success" role="status">
          <p style={{ margin: 0 }}>
            <strong>Submitted to the employer</strong>
            {app.submitted_at && <> on {formatDateTime(app.submitted_at)}</>}
            {app.submitted_by === "user"
              ? ". You marked it as submitted."
              : " by the AI, as your settings allow."}
          </p>
          {app.browser?.confirmation && (
            <p style={{ marginBottom: 0 }}>
              The employer&apos;s confirmation: “{app.browser.confirmation}”
            </p>
          )}
          {resume && (
            <p style={{ marginBottom: 0 }}>
              <a className="btn btn--sm focus-ring" href={`/api/v1/applications/${app.id}/resume.pdf`} download>
                Download submitted resume (PDF)
              </a>
            </p>
          )}
        </div>
      )}
      {app.status === "cancelled" && (
        <div className="alert alert--info">
          <p style={{ marginTop: 0 }}>
            {(app.cancel_reason && CANCEL_REASONS[app.cancel_reason]) ?? "This application was cancelled."} Its
            history is kept below.
          </p>
          {app.cancel_reason !== "job_closed" && (
            <Button size="sm" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => void restart()}>
              {busy === "restart" ? "Starting…" : "Start again"}
            </Button>
          )}
        </div>
      )}

      {/* ----------------------------- Tailored resume ----------------------------- */}
      {resume && app.status !== "cancelled" && !tailoring && (
        <section className="section-card" aria-labelledby="tailored-h">
          <div className="row" style={{ marginBottom: "0.5rem" }}>
            <h2 id="tailored-h" style={{ margin: 0 }}>Tailored resume</h2>
            <span className="meta">Version {resume.version}</span>
            <span className="spacer" />
            {app.status === "resume_review" && app.ai_tailoring_enabled && (
              <Button size="sm" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => void act("ai", "/tailor", { mode: "ai" }, "Tailoring again")}>
                Tailor again with AI
              </Button>
            )}
            {app.status === "ready" && (
              <Button size="sm" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => void act("version", "/resume/new-version", undefined, "New version ready to edit")}>
                Revise resume
              </Button>
            )}
          </div>
          {changes.length > 0 && app.status === "resume_review" && (
            <div className="meta" style={{ marginBottom: "0.75rem" }}>
              <strong>What the AI changed:</strong>
              <ul className="change-notes">
                {changes.map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
            </div>
          )}

          {app.status === "resume_review" && app.approval_needs_acknowledgment && (
            <div className="alert alert--warning" style={{ marginBottom: "0.75rem" }}>
              <p style={{ marginTop: 0 }}>
                Some items aren&apos;t in your approved resume (they&apos;re listed and marked under
                “Edit resume”). Fix them, or confirm they&apos;re accurate before approving.
              </p>
              <Checkbox isSelected={ack} onChange={setAck}>
                I&apos;ve checked the flagged items and they&apos;re accurate
              </Checkbox>
            </div>
          )}

          <Tabs defaultSelectedKey={app.status === "resume_review" ? "edit" : "diff"}>
            <TabList aria-label="Tailored resume views" className="tabs-list">
              <Tab id="diff" className="tab">What changed</Tab>
              <Tab id="edit" className="tab">{app.status === "resume_review" ? "Edit resume" : "Resume"}</Tab>
            </TabList>
            <TabPanel id="diff" className="tab-panel">
              {app.master_content && resume.structured_content ? (
                <ResumeDiff before={renderResumeText(app.master_content)} after={renderResumeText(resume.structured_content)} />
              ) : (
                <p className="muted">The resume this was tailored from is no longer available.</p>
              )}
            </TabPanel>
            <TabPanel id="edit" className="tab-panel">
              <ResumeEditor key={`${resume.id}:${resume.updated_at}`} resume={resume} variant="tailored" onApprove={approve} />
            </TabPanel>
          </Tabs>
        </section>
      )}

      <History events={events} />

      {app.status !== "cancelled" && app.status !== "submitted" && (
        <div>
          <Button variant="danger" size="sm" isDisabled={busy !== null} disabledReason={BUSY} onPress={() => setConfirmCancel(true)}>
            Cancel application
          </Button>
        </div>
      )}
      <ConfirmDialog
        isOpen={confirmSubmitted}
        onOpenChange={setConfirmSubmitted}
        title="Mark this application as submitted?"
        message={
          app.browser?.status === "active"
            ? "Only do this once the employer has your application. The browser is closed, and the application moves to Applications → Submitted. This can't be undone."
            : "Only do this once the employer has your application. It moves to Applications → Submitted. This can't be undone."
        }
        confirmLabel="Mark as submitted"
        pending={busy !== null}
        onConfirm={async () => {
          if (await act("submitted", "/mark-submitted", undefined, "Marked as submitted")) setConfirmSubmitted(false);
        }}
      />
      <ConfirmDialog
        isOpen={confirmCancel}
        onOpenChange={setConfirmCancel}
        title="Cancel this application?"
        message="Work on this application stops. Its history and tailored resume are kept, and you can start again later while the job is selected."
        confirmLabel="Cancel application"
        tone="danger"
        pending={busy !== null}
        onConfirm={async () => {
          if (await act("cancel", "/cancel", undefined, "Application cancelled")) setConfirmCancel(false);
        }}
      />
    </div>
  );
}

// The user can record that they submitted it themselves from these statuses.
const CAN_MARK_SUBMITTED = new Set<Application["status"]>([
  "tailoring_failed",
  "resume_review",
  "ready",
  "filling",
  "form_filled",
]);

const STEPS = [
  { key: "selected", label: "Job selected" },
  { key: "resume", label: "Tailored resume approved" },
  { key: "fill", label: "Application filled in" },
  { key: "submit", label: "Reviewed and submitted" },
] as const;

function Steps({ app }: { app: Application }) {
  const done = {
    selected: true,
    resume: Boolean(app.resume_approved_at),
    fill: app.status === "form_filled" || app.status === "submitted",
    submit: app.status === "submitted",
  };
  const current =
    app.status === "cancelled" || done.submit
      ? null
      : done.fill
        ? "submit"
        : done.resume
          ? "fill"
          : "resume";
  return (
    <ol className="steps" aria-label="Approval steps">
      {STEPS.map((s, i) => {
        const state = done[s.key] ? "done" : s.key === current ? "current" : "todo";
        return (
          <li key={s.key} className={`step step--${state}`} aria-current={state === "current" ? "step" : undefined}>
            <span className="step-num" aria-hidden="true">{state === "done" ? "✓" : i + 1}</span>
            <span>
              {s.label}
              <span className="visually-hidden">
                {state === "done" ? " (done)" : state === "current" ? " (current step)" : " (not yet)"}
              </span>
              {s.key === "selected" && <span className="meta"> · {formatDateTime(app.selected_at)}</span>}
              {s.key === "resume" && app.resume_approved_at && (
                <span className="meta"> · {formatDateTime(app.resume_approved_at)}</span>
              )}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function ResumeDiff({ before, after }: { before: string[]; after: string[] }) {
  const lines = useMemo(() => diffLines(before, after), [before, after]);
  const changed = lines.filter((l) => l.kind !== "same").length;
  return (
    <div className="stack" style={{ gap: "0.5rem", marginTop: "0.75rem" }}>
      <p className="meta" style={{ margin: 0 }}>
        {changed === 0
          ? "No differences from your approved resume."
          : "Compared with your approved resume: added lines are marked +, removed lines −."}
      </p>
      <div className="resume-diff" role="region" aria-label="Differences from your approved resume" tabIndex={0}>
        {lines.map((l, i) =>
          l.kind === "same" ? (
            <div key={i} className="diff-line">{l.text || " "}</div>
          ) : l.kind === "added" ? (
            <ins key={i} className="diff-line diff-added">
              <span aria-hidden="true">+ </span>
              <span className="visually-hidden">Added: </span>
              {l.text || " "}
            </ins>
          ) : (
            <del key={i} className="diff-line diff-removed">
              <span aria-hidden="true">− </span>
              <span className="visually-hidden">Removed: </span>
              {l.text || " "}
            </del>
          ),
        )}
      </div>
    </div>
  );
}

function History({ events }: { events: JobEvent[] }) {
  return (
    <Disclosure className="section-card">
      <Heading level={2} style={{ margin: 0, fontSize: "1rem" }}>
        <AriaButton slot="trigger" className="disclosure-trigger">
          <span aria-hidden="true">▸</span> History ({events.length})
        </AriaButton>
      </Heading>
      <DisclosurePanel>
        <ol className="timeline">
          {[...events].reverse().map((e) => (
            <li key={e.id}>
              <span>{describeEvent(e)}</span>
              <span className="meta">
                {eventActor(e)} · {formatDateTime(e.created_at)}
              </span>
            </li>
          ))}
        </ol>
      </DisclosurePanel>
    </Disclosure>
  );
}

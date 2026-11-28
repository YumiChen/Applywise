import type { Metadata } from "next";
import Link from "next/link";

import { ACTION_LABELS } from "@/lib/application-labels";
import {
  getAnswers,
  getAttention,
  getCurrentUser,
  getDiscoverySummary,
  getResumes,
} from "@/lib/api-server";
import {
  RECOMMENDATION_LABELS,
  STATUS_TEXT,
  formatLocation,
  recommendationTone,
  relativeDate,
} from "@/lib/job-labels";

export const metadata: Metadata = { title: "Dashboard" };

export default async function DashboardPage() {
  const [user, resumes, answers, discovery, attention] = await Promise.all([
    getCurrentUser(),
    getResumes(),
    getAnswers(),
    getDiscoverySummary(),
    getAttention(),
  ]);
  const configured = discovery.matching_status !== "not_configured";
  const counts = discovery.counts;
  const reviewed = counts.shortlisted + counts.selected + counts.rejected + counts.closed + (counts.applied ?? 0);
  const discovered = counts.to_review + reviewed;
  const active = resumes.find((r) => r.is_active);
  const draftsToReview = resumes.filter((r) => r.approval_status === "draft").length;
  const answered = answers.filter((a) => a.answer_state !== "unanswered").length;

  const steps = [
    { label: "Create your account", detail: "Signed in with a passwordless email link.", done: true },
    {
      label: "Build your career profile",
      detail: active
        ? `Active resume: ${active.label} (version ${active.version}).`
        : draftsToReview
          ? `${draftsToReview} resume draft${draftsToReview === 1 ? "" : "s"} waiting for your review.`
          : "Upload a resume or enter your experience, then review and approve it.",
      done: Boolean(active),
      href: "/profile",
      cta: active ? "Manage" : draftsToReview ? "Review" : "Start",
    },
    {
      label: "Save common application answers",
      detail: answered
        ? `${answered} answer${answered === 1 ? "" : "s"} saved. All optional.`
        : "Work eligibility, availability, links and optional self-identification.",
      done: answered > 0,
      href: "/answers",
      cta: answered ? "Edit" : "Start",
    },
    {
      label: "Set job preferences",
      detail: configured
        ? `Showing jobs that score ${discovery.minimum_match_score} or higher.`
        : "Titles, locations, salary, work mode and your minimum match score.",
      done: configured,
      href: "/preferences",
      cta: configured ? "Edit" : "Start",
    },
    {
      label: "Review matched jobs",
      detail: "Shortlist, reject, or select jobs to apply for. Nothing is submitted unless you choose to.",
      done: reviewed > 0,
      href: configured ? "/jobs" : undefined,
      cta: counts.to_review ? "Review" : "Open",
    },
  ];

  return (
    <>
      <header className="page-header">
        <h1>Welcome{user ? `, ${user.email.split("@")[0]}` : ""}</h1>
        <p className="muted">
          ApplyWise finds and ranks jobs for you and helps prepare each application. You approve
          every job, every tailored resume and every submission.
        </p>
      </header>
      {attention.length > 0 && (
        <section className="card stack attention-card" aria-labelledby="attention-heading" style={{ marginBottom: "1.5rem" }}>
          <div className="row">
            <h2 id="attention-heading" style={{ margin: 0 }}>
              <span aria-hidden="true">⚠ </span>
              {attention.length} application{attention.length === 1 ? " needs" : "s need"} your action
            </h2>
            <span className="spacer" />
            <Link href="/applications" className="btn btn--sm focus-ring">
              All applications
            </Link>
          </div>
          <ul className="list">
            {attention.map((item) => (
              <li key={item.application_id}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <strong>
                    {item.job_title}
                    {item.company ? ` · ${item.company}` : ""}
                  </strong>
                  <div className="attention-detail">
                    {ACTION_LABELS[item.action].detail}{" "}
                    <span className="meta">· Updated {relativeDate(item.since)}</span>
                  </div>
                </div>
                <Link href={`/applications/${item.application_id}`} className="btn btn--sm btn--primary focus-ring">
                  {ACTION_LABELS[item.action].label}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      {configured && (
        <section className="stack" aria-labelledby="discovery-heading" style={{ marginBottom: "1.5rem" }}>
          <h2 id="discovery-heading" className="visually-hidden">
            Job discovery
          </h2>
          <div className="stat-grid">
            <Link href="/jobs" className="stat focus-ring">
              <div className="stat-value">{discovered}</div>
              <div className="stat-label">Matching jobs discovered</div>
            </Link>
            <Link href="/jobs" className="stat focus-ring">
              <div className="stat-value">{counts.to_review}</div>
              <div className="stat-label">Awaiting your review</div>
            </Link>
            <div className="stat">
              <div className="stat-value">{counts.shortlisted}</div>
              <div className="stat-label">Shortlisted</div>
            </div>
            <div className="stat">
              <div className="stat-value">{counts.selected}</div>
              <div className="stat-label">Selected to apply</div>
            </div>
          </div>
          <p className="meta" role="status">
            {STATUS_TEXT[discovery.matching_status]}
          </p>
          <div className="card stack">
            <div className="row">
              <h3 style={{ margin: 0 }}>Latest matching opportunities</h3>
              <span className="spacer" />
              <Link href="/jobs" className="btn btn--sm focus-ring">
                See all
              </Link>
            </div>
            {discovery.top_matches.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>
                No new matches waiting for review yet.
              </p>
            ) : (
              <ul className="list">
                {discovery.top_matches.map((job) => (
                  <li key={job.id}>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <strong>{job.title}</strong>
                      <div className="meta">
                        {[job.company, formatLocation(job)].filter(Boolean).join(" · ")}
                      </div>
                    </div>
                    <span className={recommendationTone(job.match.recommendation)}>
                      {job.match.overall_score} · {RECOMMENDATION_LABELS[job.match.recommendation]}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      )}
      <section className="card stack" aria-labelledby="getting-started">
        <h2 id="getting-started">Getting started</h2>
        <ol className="checklist">
          {steps.map((step) => (
            <li key={step.label}>
              <span className={`check${step.done ? " check--done" : ""}`} aria-hidden="true">
                {step.done ? "✓" : ""}
              </span>
              <div style={{ flex: 1 }}>
                <strong>{step.label}</strong>
                <span className="visually-hidden">{step.done ? " (done)" : " (not done)"}</span>
                <div className="muted">{step.detail}</div>
              </div>
              {step.href && (
                <Link href={step.href} className="btn btn--sm focus-ring">
                  {step.cta}
                </Link>
              )}
            </li>
          ))}
        </ol>
      </section>
    </>
  );
}

"use client";

import Link from "next/link";
import { type Ref, useState } from "react";
import { Button as AriaButton, Disclosure, DisclosurePanel, Heading } from "react-aria-components";

import { Checkbox } from "@/components/fields";
import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";
import {
  RECOMMENDATION_LABELS,
  employmentTypeLabel,
  formatLocation,
  formatSalary,
  recommendationTone,
  relativeDate,
  workModeLabel,
} from "@/lib/job-labels";
import { STATUS_LABELS, statusBadgeClass } from "@/lib/application-labels";
import type { DiscoveryView, JobDetail, JobSummary, ReviewDecision } from "@/lib/types";

export type Decision = Exclude<ReviewDecision, "approved_for_preparation"> | null;

const AVAILABILITY_NOTE: Partial<Record<JobSummary["availability_status"], string>> = {
  stale: "This listing is old and may no longer be open.",
  expired: "This job is closed: it no longer accepts applications.",
  unavailable: "This listing is no longer available.",
};

export function JobCard({
  job,
  view,
  busy,
  onDecide,
  titleRef,
  picked,
  onPick,
}: {
  job: JobSummary;
  view: DiscoveryView;
  busy: boolean;
  onDecide: (job: JobSummary, decision: Decision) => void;
  titleRef?: Ref<HTMLHeadingElement>;
  /** Multi-select (Shortlisted): whether this job is picked for "Apply to selected jobs". */
  picked?: boolean;
  onPick?: (picked: boolean) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  async function toggle(open: boolean) {
    setExpanded(open);
    if (open && !detail) {
      setLoadError(null);
      try {
        setDetail(await api<JobDetail>(`/jobs/${job.id}`));
      } catch (e) {
        setLoadError(
          e instanceof ApiError && e.status === 404
            ? "This job is no longer in your matches (your minimum score or preferences may have changed)."
            : "Couldn't load the full listing. Try again.",
        );
      }
    }
  }

  const m = job.match;
  // Distinct facts only: a remote job's location and work mode are both "Remote".
  const facts = [
    ...new Map(
      [
        formatLocation(job),
        workModeLabel(job.work_mode),
        employmentTypeLabel(job.employment_type),
        formatSalary(job),
        job.posted_at ? `Posted ${relativeDate(job.posted_at)}` : "Posting date unknown",
      ]
        .filter((f): f is string => Boolean(f))
        .map((f) => [f.trim().toLowerCase(), f] as const),
    ).values(),
  ];
  const headingId = `job-${job.id}-title`;
  const canSelect = view === "to_review" || view === "shortlisted";

  return (
    <article className="job-card" aria-labelledby={headingId}>
      <div className="job-head">
        {onPick && (
          <div className="job-pick">
            <Checkbox isSelected={picked ?? false} onChange={onPick} isDisabled={busy}>
              <span className="visually-hidden">Pick {job.title} to apply</span>
            </Checkbox>
          </div>
        )}
        <div style={{ flex: 1, minWidth: 0 }}>
          <h3 className="job-title" id={headingId} ref={titleRef} tabIndex={-1}>
            {job.title}
          </h3>
          <div className="job-company">
            {job.company ?? "Company not stated"}
            {job.from_link && (
              <>
                {" "}
                <span className="badge badge--info">Added from link</span>
              </>
            )}
          </div>
          <ul className="job-facts" aria-label="Job details">
            {facts.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </div>
        <div className="score" aria-label={`Match score ${m.overall_score} out of 100`}>
          <div>
            <span className="score-num">{m.overall_score}</span>
            <span className="score-max">/100</span>
          </div>
          <span className={recommendationTone(m.recommendation)}>
            {RECOMMENDATION_LABELS[m.recommendation]}
          </span>
        </div>
      </div>

      {job.application && (
        <p className="row" style={{ margin: "0.5rem 0" }}>
          <span className={statusBadgeClass(job.application.status)}>
            {STATUS_LABELS[job.application.status].label}
          </span>
          <Link href={`/applications/${job.application.id}`}>Open application</Link>
        </p>
      )}
      {AVAILABILITY_NOTE[job.availability_status] && (
        <p className="alert alert--warning">{AVAILABILITY_NOTE[job.availability_status]}</p>
      )}
      <p className="job-excerpt">{job.excerpt ?? "No description provided."}</p>

      <Disclosure isExpanded={expanded} onExpandedChange={(open) => void toggle(open)}>
        <Heading level={4} style={{ margin: 0, fontSize: "inherit" }}>
          <AriaButton slot="trigger" className="disclosure-trigger">
            <span aria-hidden="true">{expanded ? "▾" : "▸"}</span>
            {expanded ? "Hide full description and match scores" : "Read full description and match scores"}
          </AriaButton>
        </Heading>
        <DisclosurePanel className="job-panel">
          {loadError && (
            <div className="alert alert--error" role="alert">
              {loadError}
            </div>
          )}
          {!detail && !loadError && expanded && (
            <div className="status-line" role="status">
              <span className="spinner" aria-hidden="true" /> Loading full listing…
            </div>
          )}
          {detail && (
            <>
              <section aria-label="Full job description">
                <h4 className="subhead">Job description</h4>
                {detail.description ? (
                  <div className="job-desc" tabIndex={0} role="region" aria-label="Job description text">
                    {detail.description}
                  </div>
                ) : (
                  <p className="muted">No description provided.</p>
                )}
                <p className="meta" style={{ marginTop: "0.5rem" }}>
                  Source: {detail.source}
                  {detail.posted_at && ` · Posted ${new Date(detail.posted_at).toLocaleDateString()}`}
                  {" · "}Availability: {detail.availability_status === "unknown" ? "not confirmed" : detail.availability_status}
                </p>
              </section>
              <MatchDetails job={detail} />
            </>
          )}
        </DisclosurePanel>
      </Disclosure>

      {job.applied_elsewhere && (
        <p className="row" style={{ margin: "0.5rem 0" }}>
          <span className="badge badge--info">Applied elsewhere</span>
          <span className="meta">You applied for this job outside ApplyWise.</span>
        </p>
      )}

      <div className="job-actions">
        {canSelect && (
          <>
            <Button
              size="sm"
              variant="primary"
              isDisabled={busy}
              disabledReason="Saving your choice for this job."
              onPress={() => onDecide(job, "selected")}
            >
              Select to apply
            </Button>
            <Button
              size="sm"
              isDisabled={busy}
              disabledReason="Saving your choice for this job."
              onPress={() => onDecide(job, "applied")}
            >
              Already applied
            </Button>
          </>
        )}
        {view === "to_review" && (
          <>
            <Button size="sm" isDisabled={busy} disabledReason="Saving your choice for this job." onPress={() => onDecide(job, "shortlisted")}>
              Shortlist
            </Button>
            <Button size="sm" variant="danger" isDisabled={busy} disabledReason="Saving your choice for this job." onPress={() => onDecide(job, "rejected")}>
              Reject
            </Button>
          </>
        )}
        {view === "shortlisted" && (
          <Button size="sm" variant="danger" isDisabled={busy} disabledReason="Saving your choice for this job." onPress={() => onDecide(job, "rejected")}>
            Reject
          </Button>
        )}
        {view !== "to_review" && !(view === "applied" && !job.applied_elsewhere) && (
          <Button size="sm" isDisabled={busy} disabledReason="Saving your choice for this job." onPress={() => onDecide(job, null)}>
            {view === "selected"
              ? job.application ? "Undo selection and cancel application" : "Undo selection"
              : view === "closed"
                ? "Remove"
                : view === "applied"
                  ? "Not applied: move back to review"
                  : "Move back to review"}
          </Button>
        )}
        <span className="spacer" />
        {job.job_url ? (
          <a
            className="btn btn--sm focus-ring"
            href={job.job_url}
            target="_blank"
            rel="noopener noreferrer nofollow"
          >
            Open original listing<span className="visually-hidden"> (opens in a new tab)</span> ↗
          </a>
        ) : (
          <span className="meta">No link to the original listing</span>
        )}
      </div>
    </article>
  );
}

function MatchDetails({ job }: { job: JobDetail }) {
  const m = job.match;
  // Most influential first; unknown dimensions (which don't count) last.
  const dims = Object.entries(m.dimension_scores).sort(
    ([, a], [, b]) => Number(b.score != null) - Number(a.score != null) || b.weight - a.weight,
  );
  return (
    <section aria-label="Match scores">
      <h4 className="subhead">Match scores (overall {m.overall_score}/100)</h4>
      <ul className="dims">
        {dims.map(([key, d]) => (
          <li key={key} className={d.must_have_failed ? "dim-failed" : undefined}>
            <div className="dim-head">
              <span>{d.label}</span>
              <span>{d.score == null ? "Unknown" : `${d.score}/100`}</span>
            </div>
            {d.must_have_failed && <div style={{ color: "var(--danger)" }}>Fails a must-have</div>}
          </li>
        ))}
      </ul>
      <p className="meta" style={{ marginTop: "0.5rem" }}>
        Unknown means the listing doesn&apos;t say; unknown parts don&apos;t count for or against the job.
      </p>
    </section>
  );
}

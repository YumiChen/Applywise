import type { Metadata } from "next";
import Link from "next/link";

import { ACTION_LABELS, STATUS_LABELS, statusBadgeClass } from "@/lib/application-labels";
import { getApplications } from "@/lib/api-server";
import { relativeDate } from "@/lib/job-labels";

export const metadata: Metadata = { title: "Applications" };

export default async function ApplicationsPage() {
  const apps = await getApplications();
  // Those waiting for the user first.
  const active = apps
    .filter((a) => a.status !== "cancelled" && a.status !== "submitted")
    .sort((a, b) => Number(Boolean(b.action_required)) - Number(Boolean(a.action_required)));
  const waiting = active.filter((a) => a.action_required).length;
  const submitted = apps.filter((a) => a.status === "submitted");
  // Applications closed because the job stopped taking applications.
  const closed = apps.filter((a) => a.status === "cancelled" && a.cancel_reason === "job_closed");
  const cancelled = apps.filter((a) => a.status === "cancelled" && a.cancel_reason !== "job_closed");
  return (
    <>
      <header className="page-header">
        <h1>Applications</h1>
        <p className="muted">
          Every job you select gets an application here. ApplyWise tailors your resume to the job
          and you review and approve it. Nothing is sent to an employer unless you submit it, or turn on automatic submission in Settings.
        </p>
      </header>
      {apps.length === 0 ? (
        <div className="section-card">
          <p style={{ margin: 0 }}>
            No applications yet. <Link href="/jobs">Select a job</Link> to start one.
          </p>
        </div>
      ) : (
        <div className="stack">
          {waiting > 0 && (
            <div className="alert alert--warning" role="status">
              <strong>
                {waiting} application{waiting === 1 ? " needs" : "s need"} your action.
              </strong>{" "}
              They&apos;re marked below: open one to see what to do.
            </div>
          )}
          <AppList title="In progress" apps={active} empty="Nothing in progress." />
          {submitted.length > 0 && <AppList title="Submitted" apps={submitted} empty="" />}
          {closed.length > 0 && <AppList title="Closed" apps={closed} empty="" />}
          {cancelled.length > 0 && <AppList title="Cancelled" apps={cancelled} empty="" />}
        </div>
      )}
    </>
  );
}

function AppList({
  title,
  apps,
  empty,
}: {
  title: string;
  apps: Awaited<ReturnType<typeof getApplications>>;
  empty: string;
}) {
  const id = `apps-${title.toLowerCase().replaceAll(" ", "-")}`;
  return (
    <section className="section-card" aria-labelledby={id}>
      <h2 id={id}>
        {title} <span className="meta">({apps.length})</span>
      </h2>
      {apps.length === 0 ? (
        <p className="muted">{empty}</p>
      ) : (
        <ul className="app-list">
          {apps.map((a) => (
            <li key={a.id} className={`app-row${a.action_required ? " app-row--attention" : ""}`}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Link href={`/applications/${a.id}`} className="app-title">
                  {a.job.title}
                </Link>
                <div className="meta">
                  {[a.job.company, a.job.location].filter(Boolean).join(" · ") || "Company not stated"}
                  {" · "}Updated {relativeDate(a.updated_at)}
                </div>
                {a.action_required && (
                  <div className="app-action">
                    <span aria-hidden="true">⚠ </span>
                    <span className="visually-hidden">Action needed: </span>
                    {ACTION_LABELS[a.action_required].detail}
                  </div>
                )}
              </div>
              {a.action_required ? (
                <span className="badge badge--warning">{ACTION_LABELS[a.action_required].label}</span>
              ) : (
                <span className={statusBadgeClass(a.status)}>
                  {a.cancel_reason === "job_closed" ? "Job closed" : STATUS_LABELS[a.status].label}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

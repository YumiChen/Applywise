import type { Metadata } from "next";

import { getDiscoverySummary, getJobs } from "@/lib/api-server";

import { JobsBoard } from "./jobs-board";

export const metadata: Metadata = { title: "Discover Jobs" };

export default async function JobsPage() {
  const [summary, firstPage] = await Promise.all([
    getDiscoverySummary(),
    getJobs("to_review", "score"),
  ]);
  return (
    <>
      <header className="page-header">
        <h1>Discover jobs</h1>
        <p className="muted">
          Jobs matched to your active resume and preferences, best first, plus any you add from a
          link. Read the full listing and why it matched, then shortlist, reject or select it. Nothing is applied for until
          you select a job, and even then you approve each step.
        </p>
      </header>
      <JobsBoard initialSummary={summary} initialPage={firstPage} />
    </>
  );
}

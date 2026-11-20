import type { Metadata } from "next";
import Link from "next/link";

import { getPreferences, getResumes } from "@/lib/api-server";

import { PreferencesWizard } from "./preferences-wizard";

export const metadata: Metadata = { title: "Job Preferences" };

export default async function PreferencesPage() {
  const [prefs, resumes] = await Promise.all([getPreferences(), getResumes()]);
  const hasActiveResume = resumes.some((r) => r.is_active);
  return (
    <>
      <header className="page-header">
        <h1>Job preferences</h1>
        <p className="muted">
          Tell ApplyWise what you&apos;re looking for. Mark anything that&apos;s non-negotiable as a{" "}
          <strong>must-have</strong>; everything else is weighed flexibly when jobs are scored.
        </p>
      </header>
      {!hasActiveResume && (
        <div className="alert alert--warning" role="status" style={{ marginBottom: "1rem" }}>
          Jobs are matched against your active resume.{" "}
          <Link href="/profile">Approve a resume</Link> so matching can start.
        </div>
      )}
      <PreferencesWizard initial={prefs} />
    </>
  );
}

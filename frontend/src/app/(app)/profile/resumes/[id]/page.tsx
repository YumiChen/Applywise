import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { getResume } from "@/lib/api-server";

import { ResumeEditor } from "./resume-editor";

export const metadata: Metadata = { title: "Review resume" };

export default async function ResumePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const resume = await getResume(id);
  if (!resume) notFound();
  return (
    <>
      <nav aria-label="Breadcrumb" className="meta" style={{ marginBottom: "0.75rem" }}>
        <Link href="/profile">Resume &amp; Profile</Link> / {resume.label}
      </nav>
      {/* Remount when the server copy changes (e.g. extraction finished) so state is fresh. */}
      <ResumeEditor key={`${resume.id}:${resume.updated_at}`} resume={resume} />
    </>
  );
}

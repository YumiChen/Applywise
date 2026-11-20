import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { getApplication, getApplicationEvents } from "@/lib/api-server";

import { ApplicationWorkspace } from "./application-workspace";

export const metadata: Metadata = { title: "Application" };

export default async function ApplicationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const app = await getApplication(id);
  if (!app) notFound();
  const events = await getApplicationEvents(id);
  return (
    <>
      <nav aria-label="Breadcrumb" className="meta" style={{ marginBottom: "0.75rem" }}>
        <Link href="/applications">Applications</Link> / {app.job.title}
      </nav>
      {/* Keyed by id only: live updates re-render in place, so the live view and the event
          stream stay connected. */}
      <ApplicationWorkspace key={app.id} app={app} events={events} />
    </>
  );
}

import type { Metadata } from "next";

import { getSessions, getUserSettings } from "@/lib/api-server";

import { ApplicationSettings } from "./application-settings";
import { SessionsList } from "./sessions-list";

export const metadata: Metadata = { title: "Settings" };

export default async function SettingsPage() {
  const [sessions, settings] = await Promise.all([getSessions(), getUserSettings()]);
  return (
    <>
      <header className="page-header">
        <h1>Settings</h1>
        <p className="muted">Choose how applications are prepared, and manage where you&apos;re signed in.</p>
      </header>
      <section className="stack" aria-labelledby="applications-heading" style={{ marginBottom: "2rem" }}>
        <h2 id="applications-heading">Applications</h2>
        <ApplicationSettings initial={settings} />
      </section>
      <section className="stack" aria-labelledby="sessions-heading">
        <h2 id="sessions-heading">Active sessions</h2>
        <SessionsList sessions={sessions} />
      </section>
    </>
  );
}

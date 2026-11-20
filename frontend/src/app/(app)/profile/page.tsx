import type { Metadata } from "next";

import { getCapabilities, getProfile, getResumes } from "@/lib/api-server";

import { ProfileTabs } from "./profile-tabs";

export const metadata: Metadata = { title: "Resume & Profile" };

export default async function ProfilePage() {
  const [resumes, profile, capabilities] = await Promise.all([
    getResumes(),
    getProfile(),
    getCapabilities(),
  ]);
  return (
    <>
      <header className="page-header">
        <h1>Resume &amp; Profile</h1>
        <p className="muted">
          Your approved, active resume is your career profile: it&apos;s what jobs are matched
          against and what tailored resumes are built from. Nothing is used until you review and
          approve it.
        </p>
      </header>
      <ProfileTabs resumes={resumes} profile={profile} capabilities={capabilities} />
    </>
  );
}

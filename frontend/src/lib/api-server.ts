import "server-only";

import { cookies } from "next/headers";

import { backendInternalUrl } from "@/lib/server-config";
import type { SessionInfo, User, UserSettings } from "@/lib/types";

export class BackendError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Fetch from the backend inside a Server Component, forwarding the user's cookies. */
export async function backendFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const cookieHeader = (await cookies()).toString();
  const res = await fetch(`${backendInternalUrl()}/api/v1${path}`, {
    ...init,
    headers: { ...init.headers, cookie: cookieHeader, accept: "application/json" },
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* non-JSON error */
    }
    throw new BackendError(res.status, String(detail));
  }
  return (await res.json()) as T;
}

/** The signed-in user, or null when there is no valid session. */
export async function getCurrentUser(): Promise<User | null> {
  try {
    return await backendFetch<User>("/users/me");
  } catch (e) {
    if (e instanceof BackendError && e.status === 401) return null;
    throw e;
  }
}

export async function getUserSettings(): Promise<UserSettings> {
  return backendFetch<UserSettings>("/users/me/settings");
}

export async function getSessions(): Promise<SessionInfo[]> {
  return backendFetch<SessionInfo[]>("/auth/sessions");
}

export async function getResumes() {
  return backendFetch<import("@/lib/types").ResumeSummary[]>("/resumes");
}

export async function getResume(id: string) {
  try {
    return await backendFetch<import("@/lib/types").Resume>(`/resumes/${encodeURIComponent(id)}`);
  } catch (e) {
    if (e instanceof BackendError && (e.status === 404 || e.status === 422)) return null;
    throw e;
  }
}

export async function getProfile() {
  return backendFetch<import("@/lib/types").Profile>("/profile");
}

export async function getAnswers() {
  return backendFetch<import("@/lib/types").Answer[]>("/application-answers");
}

export async function getCapabilities() {
  return backendFetch<import("@/lib/types").Capabilities>("/system/capabilities");
}

export async function getPreferences() {
  return backendFetch<import("@/lib/types").JobPreferences>("/preferences");
}

export async function getDiscoverySummary() {
  return backendFetch<import("@/lib/types").DiscoverySummary>("/jobs/summary");
}

export async function getJobs(view: string, sort: string, limit = 20) {
  const q = new URLSearchParams({ view, sort, limit: String(limit) });
  return backendFetch<import("@/lib/types").JobPage>(`/jobs?${q}`);
}

export async function getApplications() {
  return backendFetch<import("@/lib/types").ApplicationSummary[]>("/applications");
}

export async function getAttention() {
  return backendFetch<import("@/lib/types").AttentionItem[]>("/applications/attention");
}

export async function getApplication(id: string) {
  try {
    return await backendFetch<import("@/lib/types").Application>(
      `/applications/${encodeURIComponent(id)}`,
    );
  } catch (e) {
    if (e instanceof BackendError && (e.status === 404 || e.status === 422)) return null;
    throw e;
  }
}

export async function getApplicationEvents(id: string) {
  return backendFetch<import("@/lib/types").JobEvent[]>(
    `/applications/${encodeURIComponent(id)}/events`,
  );
}

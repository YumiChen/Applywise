"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Tab, TabList, TabPanel, Tabs } from "react-aria-components";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Checkbox, SelectField } from "@/components/fields";
import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";
import { STATUS_TEXT, formatDateTime } from "@/lib/job-labels";
import type { DiscoverySort, DiscoverySummary, DiscoveryView, JobPage, JobSummary } from "@/lib/types";

import { AddLinks } from "./add-links";
import { type Decision, JobCard } from "./job-card";

const VIEWS: { id: DiscoveryView; label: string; empty: string }[] = [
  { id: "to_review", label: "To review", empty: "Nothing waiting for review right now." },
  { id: "shortlisted", label: "Shortlisted", empty: "Jobs you shortlist appear here." },
  { id: "selected", label: "Selected", empty: "Jobs you select to apply for appear here." },
  { id: "rejected", label: "Rejected", empty: "Jobs you reject appear here, in case you change your mind." },
  {
    id: "applied",
    label: "Applied",
    empty: "Jobs you've applied for appear here: submitted through ApplyWise, or marked “Already applied”.",
  },
  {
    id: "closed",
    label: "Closed",
    empty: "Shortlisted or selected jobs that stop taking applications move here.",
  },
];

const SORTS: { id: DiscoverySort; label: string }[] = [
  { id: "score", label: "Best match" },
  { id: "newest", label: "Newest matches" },
  { id: "posted", label: "Recently posted" },
];

const PAGE = 20;
const DECISION_TOAST: Record<string, string> = {
  shortlisted: "Shortlisted",
  rejected: "Rejected. Find it under Rejected if you change your mind.",
  selected: "Selected. Your application has started; find it under Applications.",
  applied: "Marked as already applied. Find it under Applied.",
  cleared: "Moved back to review",
};

export function JobsBoard({
  initialSummary,
  initialPage,
}: {
  initialSummary: DiscoverySummary;
  initialPage: JobPage;
}) {
  const [summary, setSummary] = useState(initialSummary);
  const [view, setView] = useState<DiscoveryView>("to_review");
  const [sort, setSort] = useState<DiscoverySort>("score");
  const [items, setItems] = useState<JobSummary[]>(initialPage.items);
  const [total, setTotal] = useState(initialPage.total);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [discovering, setDiscovering] = useState(false);
  // Shortlisted: jobs picked for "Apply to selected jobs".
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [confirmBulk, setConfirmBulk] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const titleRefs = useRef(new Map<string, HTMLHeadingElement>());
  const listHeadingRef = useRef<HTMLHeadingElement>(null);
  const status = summary.matching_status;

  const load = useCallback(
    async (v: DiscoveryView, s: DiscoverySort, offset = 0) => {
      setLoading(true);
      setError(null);
      try {
        const q = new URLSearchParams({ view: v, sort: s, limit: String(PAGE), offset: String(offset) });
        const page = await api<JobPage>(`/jobs?${q}`);
        setItems((prev) => (offset === 0 ? page.items : [...prev, ...page.items]));
        setTotal(page.total);
      } catch (e) {
        setError(e instanceof ApiError ? e.message : "Couldn't load jobs.");
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  const refreshSummary = useCallback(async () => {
    try {
      const next = await api<DiscoverySummary>("/jobs/summary");
      setSummary(next);
      return next;
    } catch {
      return null;
    }
  }, []);

  // While matching runs, poll the status; reload the list once when it finishes.
  useEffect(() => {
    if (status !== "in_progress") return;
    const timer = setInterval(async () => {
      const next = await refreshSummary();
      if (next && next.matching_status !== "in_progress") {
        void load(view, sort);
        if (next.matching_status === "ready") toast("New matches are ready");
      }
    }, 5000);
    return () => clearInterval(timer);
  }, [status, view, sort, load, refreshSummary]);

  const onLinksAdded = useCallback(() => {
    void load(view, sort);
    void refreshSummary();
  }, [load, refreshSummary, view, sort]);

  function pick(id: string, on: boolean) {
    setPicked((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  function applyToPicked() {
    if (picked.size === 0) {
      toast("Select jobs first: tick the box on each job you want to apply to.");
      return;
    }
    setConfirmBulk(true);
  }

  async function bulkApply() {
    const ids = items.filter((j) => picked.has(j.id)).map((j) => j.id);
    setBulkBusy(true);
    const started: string[] = [];
    let firstError: string | null = null;
    // One at a time: each selection starts an application (and its resume tailoring).
    for (const id of ids) {
      try {
        await api(`/jobs/${id}/review`, { method: "PUT", body: { decision: "selected" } });
        started.push(id);
      } catch (e) {
        firstError ??= e instanceof ApiError ? e.message : "Couldn't select a job.";
      }
    }
    setItems((prev) => prev.filter((j) => !started.includes(j.id)));
    setTotal((t) => Math.max(0, t - started.length));
    setPicked((prev) => new Set([...prev].filter((id) => !started.includes(id))));
    setBulkBusy(false);
    setConfirmBulk(false);
    void refreshSummary();
    if (started.length > 0) {
      toast(
        `Started ${started.length} application${started.length === 1 ? "" : "s"}. Find ${started.length === 1 ? "it" : "them"} under Applications.`,
      );
    }
    if (firstError) {
      const failed = ids.length - started.length;
      toast(`${failed} job${failed === 1 ? "" : "s"} couldn't be selected: ${firstError}`, "error");
    }
    requestAnimationFrame(() => listHeadingRef.current?.focus());
  }

  function changeView(v: DiscoveryView) {
    setPicked(new Set());
    setView(v);
    setItems([]);
    void load(v, sort);
  }

  function changeSort(label: string | null) {
    const s = SORTS.find((x) => x.label === label)?.id ?? "score";
    setSort(s);
    void load(view, s);
  }

  async function decide(job: JobSummary, decision: Decision) {
    setBusyId(job.id);
    try {
      if (decision === null) {
        await api(`/jobs/${job.id}/review`, { method: "DELETE" });
      } else {
        await api(`/jobs/${job.id}/review`, { method: "PUT", body: { decision } });
      }
      // The job leaves this view. Keep the reader's place: focus the next card's title.
      const idx = items.findIndex((j) => j.id === job.id);
      const rest = items.filter((j) => j.id !== job.id);
      setItems(rest);
      setTotal((t) => Math.max(0, t - 1));
      const next = rest[idx] ?? rest[idx - 1];
      requestAnimationFrame(() => {
        (next ? titleRefs.current.get(next.id) : listHeadingRef.current)?.focus();
      });
      toast(DECISION_TOAST[decision ?? "cleared"]);
      void refreshSummary();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Couldn't save that. Try again.", "error");
      if (e instanceof ApiError && e.status === 404) void load(view, sort);
    } finally {
      setBusyId(null);
    }
  }

  async function discoverNow() {
    setDiscovering(true);
    try {
      await api("/jobs/discover", { method: "POST" });
      toast("Looking for new jobs. This can take a few minutes.");
      setSummary((s) => ({ ...s, matching_status: "in_progress" }));
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Couldn't start a search.", "error");
    } finally {
      setDiscovering(false);
    }
  }

  if (status === "not_configured") {
    return (
      <section className="card empty">
        <h2>Set your job preferences first</h2>
        <p className="muted">Tell ApplyWise the roles, locations and pay you&apos;re looking for.</p>
        <Link href="/preferences" className="btn btn--primary focus-ring">
          Set job preferences
        </Link>
      </section>
    );
  }

  const current = VIEWS.find((v) => v.id === view)!;
  return (
    <div className="stack">
      <div className={`alert ${status === "failed" ? "alert--error" : status === "needs_resume" ? "alert--warning" : "alert--info"}`} role="status" aria-live="polite">
        <div className="status-line">
          {status === "in_progress" && <span className="spinner" aria-hidden="true" />}
          <span>
            {STATUS_TEXT[status]}
            {status === "needs_resume" && (
              <>
                {" "}
                <Link href="/profile">Go to Resume &amp; Profile</Link>
              </>
            )}
          </span>
          <span className="spacer" />
          <Button
            size="sm"
            isDisabled={discovering || status === "in_progress" || status === "needs_resume"}
            disabledReason={
              discovering
                ? "A search is starting."
                : status === "in_progress"
                  ? "A search is already running. You can search again when it finishes."
                  : "Add and activate a resume before searching for jobs."
            }
            onPress={() => void discoverNow()}
          >
            Find new jobs now
          </Button>
        </div>
        <div className="meta" style={{ marginTop: 4 }}>
          Showing jobs scoring {summary.minimum_match_score}+ (<Link href="/preferences">change</Link>)
          {summary.hidden_below_threshold > 0 &&
            ` · ${summary.hidden_below_threshold} lower-scoring job${summary.hidden_below_threshold === 1 ? " is" : "s are"} hidden`}
          {summary.last_discovery_at && ` · Last search ${formatDateTime(summary.last_discovery_at)}`}
          {summary.next_discovery_at && ` · Next ${formatDateTime(summary.next_discovery_at)}`}
        </div>
      </div>

      <AddLinks
        onAdded={onLinksAdded}
        isDisabled={status === "needs_resume" ? "Add and activate a resume first." : null}
      />

      <Tabs selectedKey={view} onSelectionChange={(k) => changeView(k as DiscoveryView)}>
        <TabList aria-label="Job lists" className="tabs-list">
          {VIEWS.map((v) => (
            <Tab key={v.id} id={v.id} className="tab">
              {v.label} <span className="badge badge--muted">{summary.counts[v.id] ?? 0}</span>
            </Tab>
          ))}
        </TabList>
        {VIEWS.map((v) => (
          <TabPanel key={v.id} id={v.id} className="tab-panel">
            <div className="toolbar">
              <h2
                // Panels mount/unmount as tabs change; never let an unmounting one clear the ref.
                ref={(el) => {
                  if (el) listHeadingRef.current = el;
                }}
                tabIndex={-1} style={{ margin: 0, flex: 1 }} className="job-title">
                {current.label}{" "}
                <span className="muted" style={{ fontWeight: 400 }}>
                  ({total} job{total === 1 ? "" : "s"})
                </span>
              </h2>
              <SelectField
                label="Sort by"
                options={SORTS.map((s) => s.label)}
                value={SORTS.find((s) => s.id === sort)!.label}
                onChange={changeSort}
              />
            </div>
            {error && (
              <div className="alert alert--error" role="alert">
                {error}{" "}
                <Button size="sm" onPress={() => void load(view, sort)}>
                  Retry
                </Button>
              </div>
            )}
            {view === "shortlisted" && (
              <div className="bulk-bar" role="group" aria-label="Apply to several jobs">
                <Checkbox
                  isSelected={items.length > 0 && items.every((j) => picked.has(j.id))}
                  onChange={(on) => setPicked(on ? new Set(items.map((j) => j.id)) : new Set())}
                  isDisabled={items.length === 0 || bulkBusy}
                >
                  Select all{items.length < total ? " shown" : ""}
                </Checkbox>
                <span className="meta" aria-live="polite">
                  {picked.size} selected
                </span>
                <span className="spacer" />
                <Button
                  variant="primary"
                  size="sm"
                  isDisabled={bulkBusy}
                  disabledReason="Starting applications."
                  onPress={applyToPicked}
                >
                  {bulkBusy ? "Starting…" : `Apply to selected jobs${picked.size ? ` (${picked.size})` : ""}`}
                </Button>
              </div>
            )}
            {items.length === 0 && !loading && !error ? (
              <div className="card empty">
                <p className="muted" style={{ margin: 0 }}>
                  {status === "in_progress" && view === "to_review"
                    ? "Matching is running. Jobs will appear here shortly."
                    : current.empty}
                </p>
              </div>
            ) : (
              <ul className="job-list" aria-busy={loading}>
                {items.map((job) => (
                  <li key={job.id}>
                    <JobCard
                      job={job}
                      view={view}
                      busy={busyId === job.id}
                      onDecide={(j, d) => {
                        pick(j.id, false);
                        void decide(j, d);
                      }}
                      picked={picked.has(job.id)}
                      onPick={view === "shortlisted" ? (on) => pick(job.id, on) : undefined}
                      titleRef={(el) => {
                        if (el) titleRefs.current.set(job.id, el);
                        else titleRefs.current.delete(job.id);
                      }}
                    />
                  </li>
                ))}
              </ul>
            )}
            {loading && (
              <div className="status-line" role="status" style={{ marginTop: "1rem" }}>
                <span className="spinner" aria-hidden="true" /> Loading jobs…
              </div>
            )}
            {!loading && items.length < total && (
              <div style={{ marginTop: "1rem", textAlign: "center" }}>
                <Button onPress={() => void load(view, sort, items.length)}>
                  Show more ({total - items.length} more)
                </Button>
              </div>
            )}
          </TabPanel>
        ))}
      </Tabs>
      <ConfirmDialog
        isOpen={confirmBulk}
        onOpenChange={(open) => !bulkBusy && setConfirmBulk(open)}
        title={`Apply to ${picked.size} job${picked.size === 1 ? "" : "s"}?`}
        message={`Each job moves to Selected and gets its own application: your resume is tailored to it, and you approve it before anything is filled in.${picked.size > 1 ? " Tailoring runs for every job, so this can take a few minutes." : ""}`}
        confirmLabel={`Start ${picked.size} application${picked.size === 1 ? "" : "s"}`}
        pending={bulkBusy}
        onConfirm={() => void bulkApply()}
      />
    </div>
  );
}

"use client";

/**
 * Add jobs by pasting their posting links. Each link is read in the background (job board API,
 * the page's structured job data, or AI), scored, and put in To review or Shortlisted. Links
 * that can't be read can be completed by hand. For sites whose pages have no job description
 * (e.g. an application form only), the user can instead enter the description with the link to
 * apply at; that job then appears in Recent links like any other.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Button as AriaButton, Disclosure, DisclosurePanel, Heading } from "react-aria-components";

import { LineField, RadioGroupField, TextAreaField } from "@/components/fields";
import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";
import type { JobLink, JobLinkMode } from "@/lib/types";

const MAX_LINKS = 20;
type Input = "link" | "manual";
const INPUTS: { value: Input; label: string }[] = [
  { value: "link", label: "Read the job from its link" },
  { value: "manual", label: "Enter the job description myself" },
];
const MODES: { value: JobLinkMode; label: string }[] = [
  { value: "review", label: "Score them and add to To review" },
  { value: "shortlist", label: "Add straight to Shortlisted" },
];
const METHOD_TEXT: Record<NonNullable<JobLink["method"]>, string> = {
  catalog: "already in the job catalog",
  ats_api: "read from the job board",
  structured_data: "read from the page",
  ai: "read by AI",
  manual: "entered by you",
};

function splitLinks(text: string): string[] {
  return Array.from(new Set(text.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean)));
}

function looksLikeLink(s: string): boolean {
  try {
    const u = new URL(s);
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

export function AddLinks({ onAdded, isDisabled }: { onAdded: () => void; isDisabled?: string | null }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [mode, setMode] = useState<JobLinkMode>("review");
  const [input, setInput] = useState<Input>("link");
  const [applyUrl, setApplyUrl] = useState("");
  const [details, setDetails] = useState<Details>(EMPTY_DETAILS);
  const [sending, setSending] = useState(false);
  const [links, setLinks] = useState<JobLink[]>([]);
  const added = useRef<Set<string> | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await api<JobLink[]>("/jobs/links");
      setLinks(next);
      const nowAdded = new Set(next.filter((l) => l.status === "added").map((l) => l.id));
      // The first load only records what's there; later loads report what's new.
      if (added.current) {
        const fresh = next.filter((l) => l.status === "added" && !added.current!.has(l.id));
        if (fresh.length > 0) {
          onAdded();
          toast(
            fresh.length === 1
              ? `Added “${fresh[0].job_title ?? "job"}” to ${fresh[0].mode === "shortlist" ? "Shortlisted" : "To review"}`
              : `Added ${fresh.length} jobs`,
          );
        }
      }
      added.current = nowAdded;
    } catch {
      /* keep what we have; the next poll retries */
    }
  }, [onAdded]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const reading = links.some((l) => l.status === "reading");
  useEffect(() => {
    if (!reading) return;
    const timer = setInterval(() => void refresh(), 3000);
    return () => clearInterval(timer);
  }, [reading, refresh]);

  const urls = splitLinks(text);
  const bad = urls.filter((u) => !looksLikeLink(u));
  const problem =
    input === "manual"
      ? !applyUrl.trim()
        ? "Enter the link to apply at."
        : !looksLikeLink(applyUrl.trim())
          ? `Not a web link: ${applyUrl.trim()}`
          : detailsProblem(details)
      : urls.length === 0
        ? "Paste at least one link."
        : bad.length > 0
          ? `Not a web link: ${bad[0]}`
          : urls.length > MAX_LINKS
            ? `Add up to ${MAX_LINKS} links at a time.`
            : null;

  async function submit() {
    setSending(true);
    try {
      if (input === "manual") {
        await api("/jobs/links/manual", {
          method: "POST",
          body: { url: applyUrl.trim(), mode, ...detailsBody(details) },
        });
        setApplyUrl("");
        setDetails(EMPTY_DETAILS);
        toast("Saved. Scoring the job…");
      } else {
        await api("/jobs/links", { method: "POST", body: { urls, mode } });
        setText("");
        toast(urls.length === 1 ? "Reading the link…" : `Reading ${urls.length} links…`);
      }
      await refresh();
    } catch (e) {
      toast(
        e instanceof ApiError ? e.message : input === "manual" ? "Couldn't add that job." : "Couldn't add those links.",
        "error",
      );
    } finally {
      setSending(false);
    }
  }

  async function dismiss(link: JobLink) {
    try {
      await api(`/jobs/links/${link.id}`, { method: "DELETE" });
      setLinks((ls) => ls.filter((l) => l.id !== link.id));
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Couldn't remove that link.", "error");
    }
  }

  const needsAttention = links.filter((l) => l.status === "failed" || l.status === "closed").length;

  return (
    <section className="section-card" aria-labelledby="add-links-h">
      <Disclosure isExpanded={open} onExpandedChange={setOpen}>
        <Heading level={2} id="add-links-h" style={{ margin: 0, fontSize: "1.05rem" }}>
          <AriaButton slot="trigger" className="disclosure-trigger">
            <span aria-hidden="true">{open ? "▾" : "▸"}</span>
            Add jobs from links
            {reading && <span className="badge badge--info">Reading…</span>}
            {!reading && needsAttention > 0 && (
              <span className="badge badge--warning">{needsAttention} need{needsAttention === 1 ? "s" : ""} attention</span>
            )}
          </AriaButton>
        </Heading>
        <DisclosurePanel>
          <div className="stack" style={{ gap: "0.75rem", marginTop: "0.75rem" }}>
            <RadioGroupField
              label="How do you want to add the job?"
              description={
                input === "manual"
                  ? "For application sites with no job description to read: paste the description and the link to apply at. The link isn't read."
                  : undefined
              }
              options={INPUTS}
              value={input}
              onChange={(v) => setInput(v as Input)}
            />
            {input === "link" ? (
              <TextAreaField
                label="Job links"
                description="Paste up to 20 links to job postings, one per line. Jobs you add are always shown, whatever their score."
                value={text}
                onChange={setText}
                rows={4}
              />
            ) : (
              <>
                <LineField
                  label="Application link"
                  description="Where you apply for this job. The AI fills in the application here."
                  value={applyUrl}
                  onChange={setApplyUrl}
                />
                <DetailsFields value={details} onChange={setDetails} />
              </>
            )}
            <RadioGroupField
              label="Where should they go?"
              options={MODES}
              value={mode}
              onChange={(v) => setMode(v as JobLinkMode)}
            />
            <div className="row">
              <Button
                variant="primary"
                isDisabled={sending || problem !== null || !!isDisabled}
                disabledReason={sending ? "Adding the links." : (isDisabled ?? problem)}
                onPress={() => void submit()}
              >
                {sending
                  ? "Adding…"
                  : input === "link" && urls.length > 1
                    ? `Add ${urls.length} jobs`
                    : "Add job"}
              </Button>
              <span className="meta">
                {input === "link" ? (
                  <>
                    Greenhouse, SmartRecruiters, Lever, Ashby, Workday and most careers pages can
                    be read. Sites that need a sign-in, like LinkedIn, can&apos;t, so you enter
                    those details yourself.
                  </>
                ) : (
                  "Only you see what you enter. The job is scored like any other."
                )}
              </span>
            </div>

            {links.length > 0 && (
              <div>
                <h3 className="subhead">Recent links</h3>
                <ul className="app-list" aria-live="polite">
                  {links.map((l) => (
                    <LinkRow key={l.id} link={l} onDismiss={() => void dismiss(l)} onSaved={() => void refresh()} />
                  ))}
                </ul>
              </div>
            )}
          </div>
        </DisclosurePanel>
      </Disclosure>
    </section>
  );
}

function LinkRow({ link, onDismiss, onSaved }: { link: JobLink; onDismiss: () => void; onSaved: () => void }) {
  const [editing, setEditing] = useState(false);
  const status = {
    reading: { label: "Reading…", cls: "badge badge--info" },
    added: { label: link.mode === "shortlist" ? "Shortlisted" : "In To review", cls: "badge" },
    closed: { label: "Job closed", cls: "badge badge--muted" },
    failed: { label: "Couldn't read", cls: "badge badge--warning" },
  }[link.status];
  const canEnter = link.status === "failed" || link.status === "closed";

  return (
    <li className="app-row" style={{ alignItems: "flex-start", flexDirection: "column", gap: "0.4rem" }}>
      <div className="row" style={{ width: "100%" }}>
        <span className={status.cls}>{status.label}</span>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ overflowWrap: "anywhere" }}>
            {link.job_title ?? (
              <a href={link.url} target="_blank" rel="noopener noreferrer nofollow">
                {link.url}
                <span className="visually-hidden"> (opens in a new tab)</span>
              </a>
            )}
          </div>
          {link.status === "added" && link.method && (
            <div className="meta">Details {METHOD_TEXT[link.method]}</div>
          )}
          {link.error && canEnter && <div className="meta">{link.error}</div>}
        </div>
        {canEnter && !editing && (
          <Button size="sm" onPress={() => setEditing(true)}>
            {link.status === "closed" ? "It's open: enter details" : "Enter details"}
          </Button>
        )}
        {canEnter && (
          <Button size="sm" onPress={onDismiss}>
            Dismiss
          </Button>
        )}
      </div>
      {editing && (
        <DetailsForm
          link={link}
          onCancel={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            onSaved();
          }}
        />
      )}
    </li>
  );
}

interface Details {
  title: string;
  company: string;
  location: string;
  description: string;
}

const EMPTY_DETAILS: Details = { title: "", company: "", location: "", description: "" };

function detailsProblem(d: Details): string | null {
  return d.title.trim().length < 2
    ? "Enter the job title."
    : d.description.trim().length < 50
      ? "Paste the job description (at least 50 characters)."
      : null;
}

function detailsBody(d: Details) {
  return {
    title: d.title.trim(),
    company: d.company.trim() || null,
    location: d.location.trim() || null,
    description: d.description.trim(),
  };
}

function DetailsFields({ value, onChange }: { value: Details; onChange: (d: Details) => void }) {
  const set = (key: keyof Details) => (v: string) => onChange({ ...value, [key]: v });
  return (
    <>
      <LineField label="Job title" value={value.title} onChange={set("title")} />
      <LineField label="Company" value={value.company} onChange={set("company")} />
      <LineField label="Location" value={value.location} onChange={set("location")} />
      <TextAreaField label="Job description" value={value.description} onChange={set("description")} rows={8} />
    </>
  );
}

function DetailsForm({ link, onCancel, onSaved }: { link: JobLink; onCancel: () => void; onSaved: () => void }) {
  const [details, setDetails] = useState<Details>(EMPTY_DETAILS);
  const [saving, setSaving] = useState(false);
  const problem = detailsProblem(details);

  async function save() {
    setSaving(true);
    try {
      await api(`/jobs/links/${link.id}/details`, { method: "POST", body: detailsBody(details) });
      toast("Saved. Scoring the job…");
      onSaved();
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Couldn't save the details.", "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="stack" style={{ gap: "0.5rem", width: "100%" }}>
      <p className="meta" style={{ margin: 0 }}>
        Open <a href={link.url} target="_blank" rel="noopener noreferrer nofollow">the posting<span className="visually-hidden"> (opens in a new tab)</span></a>{" "}
        and copy its details. Only you see what you enter.
      </p>
      <DetailsFields value={details} onChange={setDetails} />
      <div className="row">
        <Button
          variant="primary"
          size="sm"
          isDisabled={saving || problem !== null}
          disabledReason={saving ? "Saving." : problem}
          onPress={() => void save()}
        >
          {saving ? "Saving…" : "Save and add job"}
        </Button>
        <Button size="sm" onPress={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

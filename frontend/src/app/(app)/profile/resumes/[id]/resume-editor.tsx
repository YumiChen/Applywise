"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Button as AriaButton, Disclosure, DisclosurePanel, Heading } from "react-aria-components";

import { ConfirmDialog, WORKFLOW_RESET_MESSAGE } from "@/components/confirm-dialog";
import { Checkbox, LineField, ListTextField, TextAreaField } from "@/components/fields";
import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";
import { fieldKey, humanPath, statusBadge, warningText } from "@/lib/resume-labels";
import type { ExtractionWarning, Resume, StructuredResume } from "@/lib/types";

// ---------------------------------------------------------------------------------------------
// Helpers for list-valued fields edited as text
// ---------------------------------------------------------------------------------------------

const str = (v: string | null | undefined) => v ?? "";
const nul = (v: string) => (v.trim() ? v : null);

const EMPTY: StructuredResume = {
  full_name: null,
  headline: null,
  contact: { email: null, phone: null, location: null, links: [] },
  summary: null,
  experience: [],
  skills: [],
  technologies: [],
  education: [],
  certifications: [],
  languages: [],
  projects: [],
};

type FieldSpec = {
  key: string;
  label: string;
  kind: "text" | "textarea" | "lines" | "csv" | "checkbox";
  wide?: boolean;
  description?: string;
};

type SectionKey = "experience" | "education" | "certifications" | "languages" | "projects";

const SECTIONS: { key: SectionKey; title: string; noun: string; titleOf: (e: Record<string, unknown>) => string; fields: FieldSpec[]; blank: Record<string, unknown> }[] = [
  {
    key: "experience",
    title: "Experience",
    noun: "position",
    titleOf: (e) => [e.title, e.employer].filter(Boolean).join(" · ") || "New position",
    fields: [
      { key: "title", label: "Job title", kind: "text" },
      { key: "employer", label: "Employer", kind: "text" },
      { key: "location", label: "Location", kind: "text" },
      { key: "is_current", label: "I currently work here", kind: "checkbox" },
      { key: "start_date", label: "Start date", kind: "text", description: "As written, e.g. Mar 2021" },
      { key: "end_date", label: "End date", kind: "text" },
      { key: "summary", label: "Role summary", kind: "textarea", wide: true },
      { key: "responsibilities", label: "Responsibilities", kind: "lines", wide: true, description: "One per line." },
      { key: "achievements", label: "Achievements", kind: "lines", wide: true, description: "One per line. Only include results you can stand behind." },
      { key: "technologies", label: "Technologies used", kind: "csv", wide: true, description: "Comma-separated." },
    ],
    blank: { employer: null, title: null, location: null, start_date: null, end_date: null, is_current: false, summary: null, responsibilities: [], achievements: [], technologies: [] },
  },
  {
    key: "education",
    title: "Education",
    noun: "education",
    titleOf: (e) => [e.degree, e.institution].filter(Boolean).join(" · ") || "New education",
    fields: [
      { key: "institution", label: "Institution", kind: "text" },
      { key: "degree", label: "Degree", kind: "text" },
      { key: "field_of_study", label: "Field of study", kind: "text" },
      { key: "grade", label: "Grade / GPA", kind: "text" },
      { key: "start_date", label: "Start date", kind: "text" },
      { key: "end_date", label: "End date", kind: "text" },
      { key: "details", label: "Details", kind: "lines", wide: true, description: "Honours, coursework… one per line." },
    ],
    blank: { institution: null, degree: null, field_of_study: null, start_date: null, end_date: null, grade: null, details: [] },
  },
  {
    key: "certifications",
    title: "Certifications",
    noun: "certification",
    titleOf: (e) => String(e.name ?? "") || "New certification",
    fields: [
      { key: "name", label: "Name", kind: "text" },
      { key: "issuer", label: "Issuer", kind: "text" },
      { key: "date_obtained", label: "Date obtained", kind: "text" },
      { key: "expiry_date", label: "Expiry date", kind: "text" },
      { key: "credential_id", label: "Credential ID", kind: "text" },
    ],
    blank: { name: null, issuer: null, date_obtained: null, expiry_date: null, credential_id: null },
  },
  {
    key: "languages",
    title: "Languages",
    noun: "language",
    titleOf: (e) => String(e.language ?? "") || "New language",
    fields: [
      { key: "language", label: "Language", kind: "text" },
      { key: "proficiency", label: "Proficiency", kind: "text" },
    ],
    blank: { language: null, proficiency: null },
  },
  {
    key: "projects",
    title: "Projects",
    noun: "project",
    titleOf: (e) => String(e.name ?? "") || "New project",
    fields: [
      { key: "name", label: "Name", kind: "text" },
      { key: "role", label: "Role", kind: "text" },
      { key: "url", label: "URL", kind: "text" },
      { key: "start_date", label: "Start date", kind: "text" },
      { key: "end_date", label: "End date", kind: "text" },
      { key: "description", label: "Description", kind: "textarea", wide: true },
      { key: "technologies", label: "Technologies", kind: "csv", wide: true, description: "Comma-separated." },
    ],
    blank: { name: null, role: null, description: null, technologies: [], url: null, start_date: null, end_date: null },
  },
];

// ---------------------------------------------------------------------------------------------

export function ResumeEditor({
  resume,
  variant = "master",
  onApprove,
}: {
  resume: Resume;
  /** "tailored": a job-tailored draft inside an application; approval goes through `onApprove`. */
  variant?: "master" | "tailored";
  onApprove?: () => Promise<boolean>;
}) {
  const router = useRouter();
  const tailored = variant === "tailored";
  const sourceName = tailored ? "your approved resume" : "your original file";
  const [content, setContent] = useState<StructuredResume>({ ...EMPTY, ...(resume.structured_content ?? {}) });
  const [label, setLabel] = useState(resume.label);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<null | "approve" | "activate" | "delete">(null);

  const extracting = resume.extraction_status === "pending" || resume.extraction_status === "processing";
  const editable = resume.approval_status === "draft" && !extracting;
  const BUSY_REASON = "Another change to this resume is being saved.";
  const badge = statusBadge(resume);

  // Poll while the worker is extracting; the page remounts with fresh data when it finishes.
  useEffect(() => {
    if (!extracting) return;
    const t = setInterval(() => router.refresh(), 2500);
    return () => clearInterval(t);
  }, [extracting, router]);

  // Warn before leaving with unsaved edits.
  useEffect(() => {
    if (!dirty) return;
    const handler = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  const warningsByField = useMemo(() => {
    const map = new Map<string, ExtractionWarning[]>();
    for (const w of resume.extraction_warnings) {
      const k = fieldKey(w.path);
      map.set(k, [...(map.get(k) ?? []), w]);
    }
    return map;
  }, [resume.extraction_warnings]);

  const warnFor = (path: string) => {
    const ws = warningsByField.get(path);
    if (!ws?.length) return undefined;
    return ws.length === 1
      ? `“${ws[0].value}” — ${warningText(ws[0], sourceName)}. Check it's accurate.`
      : `${ws.length} items here aren't in ${sourceName}. Check they're accurate.`;
  };

  function update(mut: (c: StructuredResume) => StructuredResume) {
    setContent((c) => mut(structuredClone(c)));
    setDirty(true);
  }

  async function call<T>(name: string, fn: () => Promise<T>, success?: string): Promise<T | undefined> {
    setBusy(name);
    try {
      const out = await fn();
      if (success) toast(success);
      return out;
    } catch (e) {
      if (e instanceof ApiError && e.code === "confirmation_required") throw e;
      toast(e instanceof ApiError ? e.message : "Something went wrong", "error");
      return undefined;
    } finally {
      setBusy(null);
    }
  }

  async function save(): Promise<boolean> {
    const body: Record<string, unknown> = { label };
    if (editable) body.structured_content = content;
    const out = await call("save", () => api<Resume>(`/resumes/${resume.id}`, { method: "PATCH", body }), "Saved");
    if (out) {
      setDirty(false);
      router.refresh();
      return true;
    }
    return false;
  }

  async function approve(confirmReset = false) {
    if (dirty && !(await save())) return;
    if (tailored) {
      setBusy("approve");
      try {
        await onApprove?.();
      } finally {
        setBusy(null);
      }
      return;
    }
    try {
      const out = await call(
        "approve",
        () => api<Resume>(`/resumes/${resume.id}/approve`, { method: "POST", body: { confirm_workflow_reset: confirmReset } }),
        "Resume approved",
      );
      if (out) {
        setConfirm(null);
        router.refresh();
      }
    } catch {
      setConfirm("approve");
    }
  }

  async function activate(confirmReset = false) {
    try {
      const out = await call(
        "activate",
        () => api<Resume>(`/resumes/${resume.id}/activate`, { method: "POST", body: { confirm_workflow_reset: confirmReset } }),
        "Active resume changed",
      );
      if (out) {
        setConfirm(null);
        router.refresh();
      }
    } catch {
      setConfirm("activate");
    }
  }

  async function newVersion() {
    const out = await call("version", () => api<Resume>(`/resumes/${resume.id}/new-version`, { method: "POST" }));
    if (out) router.push(`/profile/resumes/${out.id}`);
  }

  async function retry() {
    const out = await call("retry", () => api<Resume>(`/resumes/${resume.id}/retry-extraction`, { method: "POST" }));
    if (out) router.refresh();
  }

  async function remove() {
    const out = await call("delete", () => api(`/resumes/${resume.id}`, { method: "DELETE" }).then(() => true), "Resume deleted");
    if (out) {
      setConfirm(null);
      router.replace("/profile");
      router.refresh();
    }
  }

  return (
    <div className="stack">
      {!tailored && (
      <header className="stack" style={{ gap: "0.5rem" }}>
        <div className="row">
          <h1 style={{ margin: 0 }}>{resume.label}</h1>
          <span className="meta">Version {resume.version}</span>
          {resume.is_active && <span className="badge">Active</span>}
          <span className={`badge${badge.tone ? ` badge--${badge.tone}` : ""}`}>{badge.label}</span>
        </div>
        <div className="row">
          {resume.has_original_file && (
            <a className="btn btn--sm focus-ring" href={`/api/v1/resumes/${resume.id}/file`}>
              Download original
            </a>
          )}
          {resume.approval_status !== "draft" && (
            <Button size="sm" onPress={newVersion} isDisabled={busy !== null} disabledReason={BUSY_REASON}>
              Edit as new version
            </Button>
          )}
          {resume.approval_status === "approved" && !resume.is_active && (
            <Button size="sm" onPress={() => activate(false)} isDisabled={busy !== null} disabledReason={BUSY_REASON}>
              Make active
            </Button>
          )}
          {!resume.is_active && (
            <Button size="sm" variant="danger" onPress={() => setConfirm("delete")} isDisabled={busy !== null} disabledReason={BUSY_REASON}>
              Delete
            </Button>
          )}
        </div>
      </header>
      )}

      {extracting && (
        <div className="alert alert--info" role="status" aria-live="polite">
          <strong>Extracting your details…</strong> This usually takes under a minute. You can leave
          this page and come back.
          <div className="skeleton" style={{ height: 8, marginTop: 10 }} />
        </div>
      )}
      {resume.extraction_status === "failed" && resume.extraction_error && resume.approval_status === "draft" && (
        <div className="alert alert--warning" role="alert">
          <p style={{ margin: 0 }}>{resume.extraction_error}</p>
          {!resume.extraction_error.includes("isn't configured") && (
            <Button size="sm" onPress={retry} isDisabled={busy !== null} disabledReason={BUSY_REASON} className="retry-btn">
              Retry extraction
            </Button>
          )}
        </div>
      )}
      {resume.approval_status === "draft" && !extracting && !tailored && (
        <div className="alert alert--info">
          <strong>Review before approving.</strong> Check every detail below is accurate and
          complete. Only approved resumes are used for matching and tailoring.
          {resume.generated_by?.startsWith("llm:") && " These details were extracted by AI from your file."}
        </div>
      )}
      {resume.approval_status !== "draft" && !tailored && (
        <div className="alert alert--info">
          This version is {resume.approval_status} and can&apos;t be changed. Use “Edit as new
          version” to make changes — the original stays as it is.
        </div>
      )}

      {resume.extraction_warnings.length > 0 && editable && (
        <section className="alert alert--warning" aria-labelledby="warn-h">
          <strong id="warn-h">
            {resume.extraction_warnings.length} item{resume.extraction_warnings.length === 1 ? "" : "s"} to double-check
          </strong>
          <p style={{ margin: "0.25rem 0 0" }}>
            {tailored
              ? "These aren't in your approved resume as written. Fix or remove anything that isn't accurate; reworded items only need a quick check."
              : "These weren't found word-for-word in your original file. Fix or remove anything that isn't accurate. If you added it yourself, it's fine to keep."}
          </p>
          <ul className="warning-list">
            {resume.extraction_warnings.slice(0, 12).map((w, i) => (
              <li key={i}>
                <strong>{humanPath(w.path)}:</strong> “{w.value}” — {warningText(w, sourceName)}
              </li>
            ))}
            {resume.extraction_warnings.length > 12 && <li>…and {resume.extraction_warnings.length - 12} more (marked below)</li>}
          </ul>
        </section>
      )}

      {resume.extracted_text && !tailored && (
        <Disclosure className="section-card">
          <Heading level={2} style={{ margin: 0, fontSize: "1rem" }}>
            <AriaButton slot="trigger" className="disclosure-trigger">
              <span aria-hidden="true">▸</span> Original text from your file
            </AriaButton>
          </Heading>
          <DisclosurePanel>
            <pre className="source-text" style={{ marginTop: "0.75rem" }}>{resume.extracted_text}</pre>
          </DisclosurePanel>
        </Disclosure>
      )}

      {/* ------------------------------ Basics ------------------------------ */}
      <section className="section-card">
        <h2>Basics</h2>
        <div className="grid-2">
          <LineField label="Resume name (only you see this)" value={label} onChange={(v) => { setLabel(v); setDirty(true); }} />
          <LineField label="Full name" value={str(content.full_name)} warning={warnFor("full_name")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, full_name: nul(v) }))} />
          <LineField label="Headline" value={str(content.headline)} warning={warnFor("headline")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, headline: nul(v) }))} />
          <LineField label="Email" value={str(content.contact.email)} warning={warnFor("contact.email")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, contact: { ...c.contact, email: nul(v) } }))} />
          <LineField label="Phone" value={str(content.contact.phone)} warning={warnFor("contact.phone")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, contact: { ...c.contact, phone: nul(v) } }))} />
          <LineField label="Location" value={str(content.contact.location)} warning={warnFor("contact.location")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, contact: { ...c.contact, location: nul(v) } }))} />
        </div>
        <ListTextField separator="line" label="Links" description="One per line." value={content.contact.links ?? []} warning={warnFor("contact.links")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, contact: { ...c.contact, links: v } }))} />
        <TextAreaField label="Professional summary" rows={4} value={str(content.summary)} warning={warnFor("summary")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, summary: nul(v) }))} />
      </section>

      {/* ------------------------------ Skills ------------------------------ */}
      <section className="section-card">
        <h2>Skills</h2>
        <ListTextField separator="comma" label="Skills" description="Comma-separated or one per line." value={content.skills ?? []} warning={warnFor("skills")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, skills: v }))} />
        <ListTextField separator="comma" label="Technologies & tools" description="Comma-separated or one per line." value={content.technologies ?? []} warning={warnFor("technologies")} isReadOnly={!editable} onChange={(v) => update((c) => ({ ...c, technologies: v }))} />
      </section>

      {/* -------------------------- Repeating sections -------------------------- */}
      {SECTIONS.map((section) => {
        const entries = content[section.key] as unknown as Record<string, unknown>[];
        return (
          <section key={section.key} className="section-card" aria-labelledby={`${section.key}-h`}>
            <h2 id={`${section.key}-h`}>
              {section.title} <span className="meta">({entries.length})</span>
            </h2>
            {entries.length === 0 && <p className="muted">None added.</p>}
            {entries.map((entry, i) => (
              <div key={i} className="entry" role="group" aria-label={`${section.title} ${i + 1}: ${section.titleOf(entry)}`}>
                <div className="entry-head">
                  <strong>{section.titleOf(entry)}</strong>
                  {editable && (
                    <>
                      <Button size="sm" aria-label={`Move ${section.noun} ${i + 1} up`} isDisabled={i === 0} disabledReason="Already first." onPress={() => update((c) => { const arr = c[section.key] as unknown[]; [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]]; return c; })}>↑</Button>
                      <Button size="sm" aria-label={`Move ${section.noun} ${i + 1} down`} isDisabled={i === entries.length - 1} disabledReason="Already last." onPress={() => update((c) => { const arr = c[section.key] as unknown[]; [arr[i + 1], arr[i]] = [arr[i], arr[i + 1]]; return c; })}>↓</Button>
                      <Button size="sm" variant="danger" aria-label={`Remove ${section.noun} ${i + 1}`} onPress={() => update((c) => { (c[section.key] as unknown[]).splice(i, 1); return c; })}>Remove</Button>
                    </>
                  )}
                </div>
                <div className="grid-2">
                  {section.fields.map((f) => {
                    const path = `${section.key}[${i}].${f.key}`;
                    const setVal = (val: unknown) => update((c) => { (c[section.key] as unknown as Record<string, unknown>[])[i][f.key] = val; return c; });
                    const common = { label: f.label, description: f.description, warning: warnFor(path), isReadOnly: !editable };
                    const wrap = (node: React.ReactNode) => <div key={f.key} style={f.wide ? { gridColumn: "1 / -1" } : undefined}>{node}</div>;
                    switch (f.kind) {
                      case "checkbox":
                        return wrap(<div className="field" style={{ justifyContent: "flex-end" }}><Checkbox isSelected={Boolean(entry[f.key])} isDisabled={!editable} onChange={setVal}>{f.label}</Checkbox></div>);
                      case "textarea":
                        return wrap(<TextAreaField {...common} value={str(entry[f.key] as string | null)} onChange={(v) => setVal(nul(v))} />);
                      case "lines":
                        return wrap(<ListTextField {...common} separator="line" rows={4} value={(entry[f.key] as string[]) ?? []} onChange={setVal} />);
                      case "csv":
                        return wrap(<ListTextField {...common} separator="comma" rows={2} value={(entry[f.key] as string[]) ?? []} onChange={setVal} />);
                      default: {
                        const disabled = f.key === "end_date" && Boolean(entry.is_current);
                        return wrap(<LineField {...common} isDisabled={disabled} value={disabled ? "Present" : str(entry[f.key] as string | null)} onChange={(v) => setVal(nul(v))} />);
                      }
                    }
                  })}
                </div>
              </div>
            ))}
            {editable && (
              <Button size="sm" onPress={() => update((c) => { (c[section.key] as unknown[]).push(structuredClone(section.blank)); return c; })}>
                + Add {section.noun}
              </Button>
            )}
          </section>
        );
      })}

      <div className="sticky-actions row">
        <span className="meta" aria-live="polite">{dirty ? "Unsaved changes" : "All changes saved"}</span>
        <span className="spacer" />
        <Button
          onPress={save}
          isDisabled={!dirty || busy !== null}
          disabledReason={busy !== null ? BUSY_REASON : "No changes to save."}
        >
          {busy === "save" ? "Saving…" : "Save"}
        </Button>
        {resume.approval_status === "draft" && (
          <Button variant="primary" onPress={() => approve(false)}
            isDisabled={!editable || busy !== null}
            disabledReason={busy !== null ? BUSY_REASON : "Wait for extraction to finish before approving."}
          >
            {busy === "approve" ? "Approving…" : tailored ? "Approve tailored resume" : "Approve resume"}
          </Button>
        )}
      </div>

      <ConfirmDialog
        isOpen={confirm === "approve" || confirm === "activate"}
        onOpenChange={(o) => !o && setConfirm(null)}
        title="Update your career profile?"
        message={WORKFLOW_RESET_MESSAGE}
        confirmLabel="Confirm changes"
        pending={busy !== null}
        onConfirm={() => (confirm === "approve" ? approve(true) : activate(true))}
      />
      <ConfirmDialog
        isOpen={confirm === "delete"}
        onOpenChange={(o) => !o && setConfirm(null)}
        title="Delete this resume?"
        message={`“${resume.label}” (version ${resume.version})${resume.has_original_file ? " and its original file" : ""} will be permanently deleted.`}
        confirmLabel="Delete"
        tone="danger"
        pending={busy !== null}
        onConfirm={remove}
      />
    </div>
  );
}

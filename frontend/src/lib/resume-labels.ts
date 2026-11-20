import type { ExtractionWarning, ResumeSummary } from "@/lib/types";

export function statusBadge(r: ResumeSummary): { label: string; tone: string } {
  if (r.extraction_status === "pending" || r.extraction_status === "processing")
    return { label: "Extracting…", tone: "info" };
  if (r.approval_status === "superseded") return { label: "Superseded", tone: "muted" };
  if (r.approval_status === "approved") return { label: "Approved", tone: "" };
  return { label: "Draft — needs review", tone: "warning" };
}

export function sourceLabel(r: ResumeSummary): string {
  switch (r.source) {
    case "upload":
      return r.filename ? `Uploaded ${r.filename}` : "Uploaded";
    case "manual":
      return "Entered manually";
    case "new_version":
      return "New version";
    default:
      return "Tailored";
  }
}

const REASONS: Record<ExtractionWarning["reason"], string> = {
  not_in_source: "not found in {source}",
  date_not_in_source: "date not found in {source}",
  number_not_in_source: "contains a number that isn't in {source}",
  reworded: "worded differently from {source}",
};

/** `source` names what the content was checked against (the upload, or the approved master). */
export function warningText(w: ExtractionWarning, source = "your original file"): string {
  return (REASONS[w.reason] ?? "please double-check").replace("{source}", source);
}

const SECTION_LABELS: Record<string, string> = {
  full_name: "Full name",
  headline: "Headline",
  summary: "Summary",
  contact: "Contact",
  experience: "Experience",
  skills: "Skills",
  technologies: "Technologies",
  education: "Education",
  certifications: "Certifications",
  languages: "Languages",
  projects: "Projects",
};

/** "experience[0].achievements[2]" -> "Experience #1 · achievements" */
export function humanPath(path: string): string {
  const m = path.match(/^(\w+)(?:\[(\d+)\])?(?:\.(\w+))?/);
  if (!m) return path;
  const [, section, idx, field] = m;
  const base = SECTION_LABELS[section] ?? section;
  const parts = [idx !== undefined && field ? `${base} #${Number(idx) + 1}` : base];
  if (field) parts.push(field.replaceAll("_", " "));
  return parts.join(" · ");
}

/** Field key used to attach a warning to an input: strips the trailing list index. */
export function fieldKey(path: string): string {
  return path.replace(/\[\d+\]$/, "");
}

export function formatBytes(n: number | null): string {
  if (!n) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

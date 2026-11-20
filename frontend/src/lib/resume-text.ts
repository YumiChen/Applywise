import type { StructuredResume } from "@/lib/types";

/** Plain-text rendering of a resume, one fact per line (mirrors the backend's renderer). */
export function renderResumeText(c: StructuredResume): string[] {
  const lines: string[] = [];
  const add = (parts: (string | null | undefined)[], sep = " · ") => {
    const text = parts.filter(Boolean).join(sep);
    if (text) lines.push(text);
  };
  const section = (title: string) => lines.push("", title);

  add([c.full_name]);
  add([c.headline]);
  add([c.contact?.email, c.contact?.phone, c.contact?.location, ...(c.contact?.links ?? [])]);
  if (c.summary) {
    section("SUMMARY");
    lines.push(c.summary);
  }
  if (c.experience?.length) {
    section("EXPERIENCE");
    for (const e of c.experience) {
      add([e.title, e.employer, e.location]);
      add([e.start_date, e.is_current ? "Present" : e.end_date], " – ");
      add([e.summary]);
      for (const b of [...(e.responsibilities ?? []), ...(e.achievements ?? [])]) lines.push(`• ${b}`);
      if (e.technologies?.length) lines.push(`Technologies: ${e.technologies.join(", ")}`);
    }
  }
  if (c.skills?.length || c.technologies?.length) {
    section("SKILLS");
    if (c.skills?.length) lines.push(c.skills.join(", "));
    if (c.technologies?.length) lines.push(c.technologies.join(", "));
  }
  if (c.education?.length) {
    section("EDUCATION");
    for (const ed of c.education) {
      add([ed.degree, ed.field_of_study, ed.institution]);
      add([ed.start_date, ed.end_date], " – ");
      add([ed.grade]);
      for (const d of ed.details ?? []) lines.push(`• ${d}`);
    }
  }
  if (c.certifications?.length) {
    section("CERTIFICATIONS");
    for (const ce of c.certifications) add([ce.name, ce.issuer, ce.date_obtained]);
  }
  if (c.languages?.length) {
    section("LANGUAGES");
    lines.push(
      c.languages
        .filter((l) => l.language)
        .map((l) => (l.proficiency ? `${l.language} (${l.proficiency})` : l.language))
        .join(", "),
    );
  }
  if (c.projects?.length) {
    section("PROJECTS");
    for (const p of c.projects) {
      add([p.name, p.role, p.url]);
      add([p.description]);
      if (p.technologies?.length) lines.push(`Technologies: ${p.technologies.join(", ")}`);
    }
  }
  while (lines.length && lines[0] === "") lines.shift();
  return lines;
}

export type DiffLine = { kind: "same" | "added" | "removed"; text: string };

/** Line diff (longest common subsequence). Resumes are small, so O(n·m) is fine. */
export function diffLines(before: string[], after: string[]): DiffLine[] {
  const n = before.length;
  const m = after.length;
  const lcs: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lcs[i][j] = before[i] === after[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (before[i] === after[j]) {
      out.push({ kind: "same", text: before[i] });
      i++;
      j++;
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
      out.push({ kind: "removed", text: before[i++] });
    } else {
      out.push({ kind: "added", text: after[j++] });
    }
  }
  while (i < n) out.push({ kind: "removed", text: before[i++] });
  while (j < m) out.push({ kind: "added", text: after[j++] });
  return out;
}

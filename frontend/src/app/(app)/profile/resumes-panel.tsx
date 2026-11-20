"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { DropZone, FileTrigger, Text } from "react-aria-components";

import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, api, apiUpload } from "@/lib/api-client";
import { formatBytes, sourceLabel, statusBadge } from "@/lib/resume-labels";
import type { Capabilities, Resume, ResumeSummary } from "@/lib/types";

const ACCEPT = [
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "text/plain",
];
const fmt = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

export function ResumesPanel({
  resumes,
  capabilities,
}: {
  resumes: ResumeSummary[];
  capabilities: Capabilities;
}) {
  const router = useRouter();
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ai = capabilities.ai_tasks.resume_extraction;

  async function upload(file: File) {
    setError(null);
    if (file.size > capabilities.max_upload_mb * 1024 * 1024) {
      setError(`That file is larger than ${capabilities.max_upload_mb} MB.`);
      return;
    }
    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const resume = await apiUpload<Resume>("/resumes/upload", form);
      toast("Resume uploaded");
      router.push(`/profile/resumes/${resume.id}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Upload failed. Please try again.");
      setUploading(false);
    }
  }

  async function createManual() {
    try {
      const resume = await api<Resume>("/resumes/manual", {
        method: "POST",
        body: { label: "My resume" },
      });
      router.push(`/profile/resumes/${resume.id}`);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Could not create resume", "error");
    }
  }

  return (
    <div className="stack">
      <div className="grid-2" style={{ gap: "1rem" }}>
        <DropZone
          className="dropzone"
          aria-label="Upload a resume"
          isDisabled={uploading}
          getDropOperation={(types) =>
            ACCEPT.some((t) => types.has(t)) ? "copy" : "cancel"
          }
          onDrop={async (e) => {
            const item = e.items.find((i) => i.kind === "file");
            if (item && item.kind === "file") await upload(await item.getFile());
          }}
        >
          <strong>Upload a resume</strong>
          <Text slot="label" className="muted">
            Drop a PDF, DOCX or TXT file here (max {capabilities.max_upload_mb} MB).
          </Text>
          {uploading ? (
            <Button variant="primary" isDisabled disabledReason="A resume is uploading.">
              Uploading…
            </Button>
          ) : (
            <FileTrigger
              acceptedFileTypes={[...ACCEPT, ".pdf", ".docx", ".txt"]}
              onSelect={(files) => {
                const f = files?.[0];
                if (f) void upload(f);
              }}
            >
              <Button variant="primary">Choose file</Button>
            </FileTrigger>
          )}
          <span className="meta">
            {ai.enabled
              ? `We'll extract your details with AI (${ai.model}) for you to review.`
              : "AI extraction is off on this server — you'll fill in the form yourself."}
          </span>
        </DropZone>
        <div className="dropzone">
          <strong>Enter it manually</strong>
          <span className="muted">Type in your experience, education and skills.</span>
          <Button onPress={createManual}>Start from scratch</Button>
        </div>
      </div>
      {error && (
        <p className="alert alert--error" role="alert">
          {error}
        </p>
      )}

      <h2 style={{ marginTop: "0.5rem" }}>Your resumes</h2>
      {resumes.length === 0 ? (
        <div className="card muted">
          No resumes yet. Upload one or enter your details to build your career profile.
        </div>
      ) : (
        <ul className="list" aria-label="Resumes">
          {resumes.map((r) => {
            const badge = statusBadge(r);
            return (
              <li key={r.id}>
                <Link href={`/profile/resumes/${r.id}`} className="resume-row focus-ring" style={{ flex: 1 }}>
                  <div style={{ minWidth: 0 }}>
                    <div className="row" style={{ gap: "0.5rem" }}>
                      <strong>{r.label}</strong>
                      <span className="meta">v{r.version}</span>
                      {r.is_active && <span className="badge">Active</span>}
                      <span className={`badge${badge.tone ? ` badge--${badge.tone}` : ""}`}>
                        {badge.label}
                      </span>
                    </div>
                    <div className="meta">
                      {sourceLabel(r)}
                      {r.size_bytes ? ` · ${formatBytes(r.size_bytes)}` : ""} · Created{" "}
                      {fmt.format(new Date(r.created_at))}
                    </div>
                  </div>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

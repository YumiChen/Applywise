import type {
  ApplicationAction,
  ApplicationStatus,
  ApplicationSummary,
  BrowserControl,
  JobEvent,
} from "@/lib/types";

export const STATUS_LABELS: Record<ApplicationStatus, { label: string; tone: string }> = {
  tailoring_queued: { label: "Tailoring resume…", tone: "info" },
  tailoring: { label: "Tailoring resume…", tone: "info" },
  tailoring_failed: { label: "Tailoring failed", tone: "danger" },
  resume_review: { label: "Review tailored resume", tone: "warning" },
  ready: { label: "Resume approved", tone: "" },
  filling: { label: "Filling in application", tone: "info" },
  form_filled: { label: "Form filled in", tone: "warning" },
  submitted: { label: "Submitted", tone: "" },
  cancelled: { label: "Cancelled", tone: "muted" },
};

export function statusBadgeClass(status: ApplicationStatus): string {
  const tone = STATUS_LABELS[status].tone;
  return `badge${tone ? ` badge--${tone}` : ""}`;
}

export const CANCEL_REASONS: Record<NonNullable<ApplicationSummary["cancel_reason"]>, string> = {
  user_cancelled: "You cancelled this application.",
  job_unselected: "Cancelled because the job was moved out of Selected.",
  career_profile_changed:
    "Cancelled because your resume or job preferences changed. You can start again with your current resume.",
  applied_elsewhere: "Cancelled because you marked the job as already applied for elsewhere.",
  job_closed:
    "Closed: the employer's site says this job no longer accepts applications, so the browser was closed to stop its fees. The job is under Jobs → Closed.",
};

export function isTailoring(status: ApplicationStatus): boolean {
  return status === "tailoring_queued" || status === "tailoring";
}

const ACTOR = { user: "You", system: "ApplyWise", ai: "AI" } as const;

export function describeEvent(e: JobEvent): string {
  switch (e.event_type) {
    case "application.created":
      return "Application started from your selection";
    case "tailoring.started":
      return "Started tailoring your resume to this job";
    case "tailoring.completed": {
      const n = Number(e.data.warnings ?? 0);
      return `Tailored resume ready for review${n ? ` (${n} item${n === 1 ? "" : "s"} to check)` : ""}`;
    }
    case "tailoring.failed":
      return "Tailoring failed";
    case "tailoring.requested":
      return "Asked AI to tailor the resume again";
    case "tailoring.requeued":
      return "Tailoring restarted after an interruption";
    case "tailoring.manual":
      return e.data.reason === "ai_disabled"
        ? "Copied your resume for you to tailor (AI tailoring isn't configured)"
        : "Copied your resume for you to tailor yourself";
    case "tailoring.manual_requested":
      return "Chose to tailor the resume yourself";
    case "resume.approved":
      return "Tailored resume approved";
    case "resume.new_version":
      return "Started a new version of the tailored resume";
    case "browser.started":
      return "Opened a cloud browser to fill in the application";
    case "browser.agent_started":
      return Number(e.data.run ?? 1) > 1 ? "AI continued filling in the form" : "AI started filling in the form";
    case "browser.live_view_ready":
      return "Live view available";
    case "browser.agent_stopped":
      return `AI stopped: ${OUTCOME_LABELS[String(e.data.outcome)] ?? "see the browser"}`;
    case "browser.agent_failed":
      return "AI couldn't finish this step";
    case "browser.user_took_control":
      return "You took control of the browser";
    case "browser.handed_back":
      if (e.data.cover_letter) return "AI continued with the cover letter";
      return e.data.with_note ? "You handed back to the AI, with a note" : "You handed back to the AI";
    case "browser.form_filled":
      return "Form filled in (not submitted)";
    case "browser.marked_filled":
      return "You marked the form as filled in";
    case "browser.resumed":
      return "Form reopened for more changes";
    case "browser.ended":
      return `Browser closed: ${BROWSER_END_REASONS[String(e.data.reason)] ?? "session ended"}`;
    case "application.submitted":
      return e.actor === "user" ? "You marked the application as submitted" : "The AI submitted the application to the employer";
    case "cover_letter.requested":
      return e.actor === "user" ? "Asked AI to write the cover letter again" : "The form asks for a cover letter: writing one";
    case "cover_letter.ready":
      return "Cover letter ready for your review";
    case "cover_letter.failed":
      return "Couldn't write the cover letter";
    case "cover_letter.approved":
      return e.actor === "user" ? "You approved the cover letter" : "Cover letter written and approved automatically";
    case "application.cancelled": {
      const reason = e.data.reason as keyof typeof CANCEL_REASONS | undefined;
      if (reason === "job_closed") return "Closed: the job no longer accepts applications";
      return reason === "career_profile_changed"
        ? "Cancelled: your resume or preferences changed"
        : reason === "job_unselected"
          ? "Cancelled: job moved out of Selected"
          : "Cancelled";
    }
    default:
      return e.event_type;
  }
}

export function eventActor(e: JobEvent): string {
  return ACTOR[e.actor] ?? e.actor;
}

/** What an application needs from the user: a short badge label and a sentence. */
export const ACTION_LABELS: Record<ApplicationAction, { label: string; detail: string }> = {
  review_resume: { label: "Review resume", detail: "Your tailored resume is ready to review and approve." },
  tailoring_failed: { label: "Tailoring failed", detail: "Tailoring the resume failed: retry, or tailor it yourself." },
  review_cover_letter: { label: "Review cover letter", detail: "The form needs a cover letter: review and approve it so the AI can continue." },
  fix_cover_letter: { label: "Write cover letter", detail: "The cover letter couldn't be written: write or fix it so the AI can continue." },
  sign_in: { label: "Sign in needed", detail: "The employer's site asks you to sign in or create an account." },
  agent_needs_you: { label: "AI needs you", detail: "The AI stopped filling in the form and needs you to do something." },
  agent_stopped: { label: "AI stopped", detail: "The AI couldn't finish: take over, or hand back to try again." },
  review_form: { label: "Check and submit", detail: "The form is filled in: check it and submit it." },
};

export const OUTCOME_LABELS: Record<string, string> = {
  submitted: "application submitted",
  form_filled: "form filled in, stopped before submitting",
  needs_sign_in: "the site asks you to sign in or create an account",
  needs_user: "needs you to do something",
  needs_cover_letter: "the form asks for a cover letter",
  job_closed: "the job no longer accepts applications",
  blocked: "the page couldn't be used",
  no_form: "no application form found",
};

export const BROWSER_END_REASONS: Record<string, string> = {
  stopped_by_user: "you closed it",
  submitted: "the application was submitted",
  job_closed: "the job no longer accepts applications",
  expired: "it was idle for too long",
  browser_stopped: "Browser Use closed it",
  time_limit: "it reached the time limit",
  start_failed: "it couldn't be started",
  missing_data: "the job or resume no longer exists",
  application_closed: "the application moved on",
  application_user_cancelled: "the application was cancelled",
  application_job_unselected: "the job was moved out of Selected",
  application_career_profile_changed: "your resume or preferences changed",
};

export const CONTROL_LABELS: Record<BrowserControl, { label: string; tone: string }> = {
  resuming: { label: "AI starting…", tone: "info" },
  ai: { label: "AI in control", tone: "info" },
  waiting: { label: "Waiting for you", tone: "warning" },
  user: { label: "You're in control", tone: "" },
};

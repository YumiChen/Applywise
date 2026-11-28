export interface User {
  id: string;
  email: string;
  created_at: string;
}

export interface SessionInfo {
  id: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  user_agent: string | null;
  ip_address: string | null;
  current: boolean;
}

export interface ContactInfo {
  email: string | null;
  phone: string | null;
  location: string | null;
  links: string[];
}

export interface Experience {
  employer: string | null;
  title: string | null;
  location: string | null;
  start_date: string | null;
  end_date: string | null;
  is_current: boolean;
  summary: string | null;
  responsibilities: string[];
  achievements: string[];
  technologies: string[];
}

export interface Education {
  institution: string | null;
  degree: string | null;
  field_of_study: string | null;
  start_date: string | null;
  end_date: string | null;
  grade: string | null;
  details: string[];
}

export interface Certification {
  name: string | null;
  issuer: string | null;
  date_obtained: string | null;
  expiry_date: string | null;
  credential_id: string | null;
}

export interface LanguageSkill {
  language: string | null;
  proficiency: string | null;
}

export interface Project {
  name: string | null;
  role: string | null;
  description: string | null;
  technologies: string[];
  url: string | null;
  start_date: string | null;
  end_date: string | null;
}

export interface StructuredResume {
  full_name: string | null;
  headline: string | null;
  contact: ContactInfo;
  summary: string | null;
  experience: Experience[];
  skills: string[];
  technologies: string[];
  education: Education[];
  certifications: Certification[];
  languages: LanguageSkill[];
  projects: Project[];
}

export type ExtractionStatus = "not_applicable" | "pending" | "processing" | "completed" | "failed";
export type ApprovalStatus = "draft" | "approved" | "superseded";

export interface ResumeSummary {
  id: string;
  label: string;
  version: number;
  resume_kind: "master" | "job_tailored";
  source: "upload" | "manual" | "new_version" | "tailored";
  approval_status: ApprovalStatus;
  is_active: boolean;
  filename: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  extraction_status: ExtractionStatus;
  source_resume_id: string | null;
  created_at: string;
  updated_at: string;
  approved_at: string | null;
}

export interface ExtractionWarning {
  path: string;
  value: string;
  reason: "not_in_source" | "date_not_in_source" | "number_not_in_source" | "reworded";
}

export interface Resume extends ResumeSummary {
  structured_content: StructuredResume | null;
  extraction_error: string | null;
  extraction_warnings: ExtractionWarning[];
  generated_by: string | null;
  has_original_file: boolean;
  extracted_text: string | null;
}

export interface ContactInformation {
  email: string | null;
  phone: string | null;
  address_line1: string | null;
  address_line2: string | null;
  city: string | null;
  region: string | null;
  postal_code: string | null;
  country: string | null;
  links: string[];
}

export interface Profile {
  legal_name: string | null;
  preferred_name: string | null;
  pronouns: string | null;
  contact_information: ContactInformation;
  career_summary: string | null;
  updated_at: string | null;
}

export type QuestionType = "text" | "textarea" | "select" | "yes_no" | "date" | "url";

export interface Answer {
  question_key: string;
  question: string;
  type: QuestionType;
  options: string[];
  help_text: string | null;
  group: string;
  sensitivity: "standard" | "sensitive" | "protected";
  is_custom: boolean;
  answer: string | null;
  answer_state: "unanswered" | "answered" | "prefer_not_to_answer";
  /** A saved answer exists but can't be decrypted (encryption key changed). Re-enter it. */
  unreadable?: boolean;
  share_policy: "ask_each_time" | "always" | "never" | null;
  updated_at: string | null;
}

export interface AiTaskStatus {
  enabled: boolean;
  model: string | null;
  reason?: string;
}

export interface Capabilities {
  ai_tasks: Record<
    "resume_extraction" | "match_scoring" | "resume_tailoring" | "question_answering",
    AiTaskStatus
  >;
  max_upload_mb: number;
  accepted_resume_types: string[];
}

// ---- Job preferences & discovery (milestone 3) ----------------------------------------------
export type WorkMode = "remote" | "hybrid" | "onsite";
export type EmploymentType = "full_time" | "part_time" | "contract" | "temporary" | "internship";
export type Seniority =
  | "intern" | "junior" | "mid" | "senior" | "lead" | "principal" | "manager" | "director" | "executive";
export type Criterion =
  | "titles" | "seniority" | "employment_type" | "industries" | "location" | "work_mode" | "salary"
  | "required_skills";

export interface JobCriteria {
  desired_titles: string[];
  seniority_levels: Seniority[];
  employment_types: EmploymentType[];
  industries: string[];
  countries: string[];
  cities: string[];
  willing_to_relocate: boolean;
  work_modes: WorkMode[];
  salary: { minimum: number | null; maximum: number | null; currency: string };
  required_skills: string[];
  preferred_skills: string[];
  excluded_companies: string[];
  other_requirements: string;
  mandatory: Criterion[];
}

export interface DiscoverySchedule {
  interval_hours: 3 | 6 | 12 | 24;
  preferred_time: string; // "HH:MM:SS"
  timezone: string;
}

export type MatchingStatus = "not_configured" | "needs_resume" | "in_progress" | "ready" | "failed";

export interface JobPreferences {
  configured: boolean;
  criteria: JobCriteria | null;
  minimum_match_score: number;
  schedule: DiscoverySchedule;
  next_discovery_at: string | null;
  last_discovery_at: string | null;
  matching_status: MatchingStatus;
  matching_error: string | null;
  updated_at: string | null;
}

export type Recommendation =
  | "excellent_match" | "strong_match" | "potential_match" | "weak_match" | "not_recommended";
export type ReviewDecision = "shortlisted" | "rejected" | "selected" | "approved_for_preparation" | "applied";
export type DiscoveryView = "to_review" | "shortlisted" | "selected" | "rejected" | "closed" | "applied";
export type DiscoverySort = "score" | "newest" | "posted";

export interface DimensionScore {
  score: number | null;
  weight: number;
  label: string;
  detail: string;
  must_have_failed: boolean;
}

export interface JobMatch {
  overall_score: number;
  recommendation: Recommendation;
  dimension_scores: Record<string, DimensionScore>;
  /** Decision model that contributed the "ai_fit" dimension, if any. */
  scoring_model: string | null;
  first_matched_at: string;
}

export interface JobSummary {
  id: string;
  title: string;
  company: string | null;
  location: string | null;
  country: string | null;
  work_mode: WorkMode | null;
  employment_type: EmploymentType | null;
  seniority: Seniority | null;
  salary_min: number | null;
  salary_max: number | null;
  currency: string | null;
  salary_period: "hour" | "month" | "year" | null;
  posted_at: string | null;
  availability_status: "unknown" | "open" | "expired" | "unavailable" | "stale";
  job_url: string | null;
  excerpt: string | null;
  has_description: boolean;
  source: string;
  /** The user added this job by pasting its link. */
  from_link: boolean;
  review_decision: ReviewDecision | null;
  /** Marked "already applied": the user applied outside ApplyWise. */
  applied_elsewhere: boolean;
  /** The in-progress application for this job, if any. */
  application: ApplicationBrief | null;
  match: JobMatch;
}

export interface JobDetail extends JobSummary {
  description: string | null;
  source_metadata: Record<string, unknown>;
  last_imported_at: string;
  review_notes: string | null;
}

export type JobLinkMode = "review" | "shortlist";

export interface JobLink {
  id: string;
  url: string;
  mode: JobLinkMode;
  status: "reading" | "added" | "closed" | "failed";
  method: "catalog" | "ats_api" | "structured_data" | "ai" | "manual" | null;
  error: string | null;
  job_id: string | null;
  job_title: string | null;
  created_at: string;
  updated_at: string;
}

export interface JobPage {
  items: JobSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface DiscoverySummary {
  matching_status: MatchingStatus;
  matching_error: string | null;
  minimum_match_score: number;
  counts: Record<DiscoveryView, number>;
  hidden_below_threshold: number;
  last_discovery_at: string | null;
  next_discovery_at: string | null;
  catalog_last_imported_at: string | null;
  top_matches: JobSummary[];
}

// --- Applications ----------------------------------------------------------------------------

export type ApplicationStatus =
  | "tailoring_queued"
  | "tailoring"
  | "tailoring_failed"
  | "resume_review"
  | "ready"
  | "filling"
  | "form_filled"
  | "submitted"
  | "cancelled";

export interface ApplicationBrief {
  id: string;
  status: ApplicationStatus;
}

export interface ApplicationJob {
  id: string;
  title: string;
  company: string | null;
  location: string | null;
  job_url: string | null;
  description: string | null;
}

export interface ApplicationSummary {
  id: string;
  status: ApplicationStatus;
  job: ApplicationJob;
  error: string | null;
  selected_at: string;
  resume_approved_at: string | null;
  submitted_at: string | null;
  /** Who submitted it: the AI (automatic submission) or the user. */
  submitted_by: "ai" | "user" | null;
  cancelled_at: string | null;
  cancel_reason:
    | "user_cancelled"
    | "job_unselected"
    | "career_profile_changed"
    | "job_closed"
    | "applied_elsewhere"
    | null;
  created_at: string;
  updated_at: string;
  /** What the user must do next, or null while nothing waits on them. */
  action_required: ApplicationAction | null;
}

export type ApplicationAction =
  | "review_resume"
  | "tailoring_failed"
  | "review_cover_letter"
  | "fix_cover_letter"
  | "sign_in"
  | "agent_needs_you"
  | "agent_stopped"
  | "review_form";

/** An application waiting for the user (polled for notifications). */
export interface AttentionItem {
  application_id: string;
  action: ApplicationAction;
  job_title: string;
  company: string | null;
  since: string;
}

export interface Application extends ApplicationSummary {
  master_resume_id: string | null;
  tailored_resume: Resume | null;
  master_content: StructuredResume | null;
  master_label: string | null;
  ai_tailoring_enabled: boolean;
  approval_needs_acknowledgment: boolean;
  browser_automation_enabled: boolean;
  browser: BrowserSession | null;
  /** Written when the employer's form asks for a cover letter. */
  cover_letter: CoverLetter | null;
  ai_cover_letters_enabled: boolean;
  /** The user's setting: AI-written cover letters wait for approval. */
  review_cover_letters: boolean;
  /** The user's settings for what the browser agent may do. */
  fill_cover_letters: boolean;
  auto_submit_applications: boolean;
}

export interface CoverLetter {
  status: "generating" | "review" | "approved" | "failed";
  text: string | null;
  error: string | null;
  approved_at: string | null;
}

export interface UserSettings {
  review_cover_letters: boolean;
  /** The browser agent ticks the terms / privacy policy consents needed to apply. */
  accept_application_consents: boolean;
  /** The browser agent fills in cover letter fields (writing a letter when a form has one). */
  fill_cover_letters: boolean;
  /** The browser agent submits a completely filled-in application. Off by default. */
  auto_submit_applications: boolean;
}

/** Who may act in the cloud browser. The AI never acts while the user is in control. */
export type BrowserControl = "resuming" | "ai" | "waiting" | "user";

export interface UnansweredQuestion {
  label: string;
  field_type: string | null;
  required: boolean;
  options: string[];
}

export interface BrowserSession {
  id: string;
  status: "active" | "ended";
  control: BrowserControl;
  outcome:
    | "submitted"
    | "form_filled"
    | "needs_sign_in"
    | "needs_user"
    | "needs_cover_letter"
    | "job_closed"
    | "blocked"
    | "no_form"
    | null;
  message: string | null;
  /** The employer's confirmation, when the AI submitted the application. */
  confirmation: string | null;
  filled_fields: string[];
  unanswered_questions: UnansweredQuestion[];
  error: string | null;
  run_count: number;
  /** Total so far: agent (model) + browser time + proxy traffic, in USD. */
  cost_usd: number;
  agent_cost_usd: number;
  browser_cost_usd: number;
  proxy_cost_usd: number;
  live_view_available: boolean;
  /** Files given to the agent to upload, named as the employer's form sees them. */
  files: { kind: "resume" | "cover_letter"; name: string }[];
  live_until: string | null;
  created_at: string;
  ended_at: string | null;
  end_reason: string | null;
}

export interface LiveView {
  url: string;
  interactive: boolean;
  live_until: string | null;
}

export interface JobEvent {
  id: number;
  event_type: string;
  actor: "user" | "system" | "ai";
  from_status: ApplicationStatus | null;
  to_status: ApplicationStatus | null;
  data: Record<string, unknown>;
  created_at: string;
}

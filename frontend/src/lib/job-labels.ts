import type {
  Criterion,
  EmploymentType,
  JobSummary,
  MatchingStatus,
  Recommendation,
  Seniority,
  WorkMode,
} from "@/lib/types";

export const WORK_MODES: { value: WorkMode; label: string }[] = [
  { value: "remote", label: "Remote" },
  { value: "hybrid", label: "Hybrid" },
  { value: "onsite", label: "On-site" },
];

export const EMPLOYMENT_TYPES: { value: EmploymentType; label: string }[] = [
  { value: "full_time", label: "Full-time" },
  { value: "part_time", label: "Part-time" },
  { value: "contract", label: "Contract" },
  { value: "temporary", label: "Temporary" },
  { value: "internship", label: "Internship" },
];

export const SENIORITY: { value: Seniority; label: string }[] = [
  { value: "intern", label: "Intern" },
  { value: "junior", label: "Junior" },
  { value: "mid", label: "Mid-level" },
  { value: "senior", label: "Senior" },
  { value: "lead", label: "Lead / Staff" },
  { value: "principal", label: "Principal" },
  { value: "manager", label: "Manager" },
  { value: "director", label: "Director" },
  { value: "executive", label: "Executive" },
];

export const CRITERION_LABELS: Record<Criterion, string> = {
  titles: "Job titles",
  seniority: "Seniority",
  employment_type: "Employment type",
  industries: "Industries",
  location: "Location",
  work_mode: "Work mode",
  salary: "Salary",
  required_skills: "Required skills",
};

/** Countries the matcher can recognise in listing locations (mirrors backend geo.py). */
export const COUNTRY_CODES = (
  "US CA GB IE AU NZ DE FR ES PT IT NL BE LU CH AT DK SE NO FI IS PL CZ SK HU RO BG GR HR SI RS " +
  "UA EE LV LT TR IL AE SA QA EG ZA NG KE MA IN PK BD LK SG MY ID PH TH VN CN HK TW JP KR MX BR " +
  "AR CL CO PE UY CR MU"
).split(" ");

const regionNames =
  typeof Intl !== "undefined" && "DisplayNames" in Intl
    ? new Intl.DisplayNames(["en"], { type: "region" })
    : null;

export function countryName(code: string): string {
  return regionNames?.of(code) ?? code;
}

export const CURRENCIES = [
  "USD", "CAD", "EUR", "GBP", "AUD", "NZD", "CHF", "SEK", "NOK", "DKK", "PLN", "CZK", "INR",
  "SGD", "HKD", "JPY", "BRL", "MXN", "ZAR", "ILS",
];

export const RECOMMENDATION_LABELS: Record<Recommendation, string> = {
  excellent_match: "Excellent match",
  strong_match: "Strong match",
  potential_match: "Potential match",
  weak_match: "Weak match",
  not_recommended: "Not recommended",
};

export function recommendationTone(r: Recommendation): string {
  if (r === "excellent_match" || r === "strong_match") return "badge";
  if (r === "potential_match") return "badge badge--info";
  if (r === "weak_match") return "badge badge--warning";
  return "badge badge--danger";
}

export const STATUS_TEXT: Record<MatchingStatus, string> = {
  not_configured: "Set your job preferences to start discovering jobs.",
  needs_resume: "Approve a resume and make it active so jobs can be matched against it.",
  in_progress: "Finding and scoring jobs for you. New matches appear here automatically.",
  ready: "Your matches are up to date.",
  failed: "The last matching run failed. It will be retried automatically.",
};

const labelOf = <T extends string>(list: { value: T; label: string }[], v: T | null) =>
  v ? (list.find((x) => x.value === v)?.label ?? v) : null;

export const workModeLabel = (v: WorkMode | null) => labelOf(WORK_MODES, v);
export const employmentTypeLabel = (v: EmploymentType | null) => labelOf(EMPLOYMENT_TYPES, v);

export function formatSalary(job: Pick<JobSummary, "salary_min" | "salary_max" | "currency" | "salary_period">): string | null {
  if (job.salary_min == null || !job.currency) return null;
  const fmt = (n: number) => {
    try {
      return new Intl.NumberFormat("en", {
        style: "currency",
        currency: job.currency!,
        maximumFractionDigits: 0,
      }).format(n);
    } catch {
      return `${job.currency} ${n.toLocaleString("en")}`;
    }
  };
  const per = { hour: " / hour", month: " / month", year: " / year" }[job.salary_period ?? "year"];
  const range = job.salary_max && job.salary_max !== job.salary_min
    ? `${fmt(job.salary_min)} – ${fmt(job.salary_max)}`
    : fmt(job.salary_min);
  return `${range}${per}`;
}

export function formatLocation(job: Pick<JobSummary, "location" | "country">): string | null {
  if (job.location && job.country && !job.location.toLowerCase().includes(countryName(job.country).toLowerCase())) {
    return `${job.location}, ${countryName(job.country)}`;
  }
  return job.location ?? (job.country ? countryName(job.country) : null);
}

export function relativeDate(iso: string | null, now = Date.now()): string | null {
  if (!iso) return null;
  const diff = now - new Date(iso).getTime();
  const h = Math.round(diff / 3_600_000);
  if (h < 1) return "just now";
  if (h < 24) return `${h} hour${h === 1 ? "" : "s"} ago`;
  const d = Math.round(h / 24);
  if (d < 30) return `${d} day${d === 1 ? "" : "s"} ago`;
  return new Date(iso).toLocaleDateString("en", { month: "short", day: "numeric", year: "numeric" });
}

export function formatDateTime(iso: string | null): string | null {
  if (!iso) return null;
  return new Date(iso).toLocaleString("en", {
    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}

/** Offset (ms) of `tz` from UTC at instant `ts`. */
function tzOffsetMs(ts: number, tz: string): number {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", {
      timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    })
      .formatToParts(new Date(ts))
      .filter((p) => p.type !== "literal")
      .map((p) => [p.type, Number(p.value)]),
  );
  const asUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
  return asUtc - Math.floor(ts / 1000) * 1000;
}

/**
 * UTC instant of a wall-clock time in `tz`. Same rule as Python's zoneinfo (fold=0), so it agrees
 * with the backend: a repeated time (clocks back) is its first occurrence; a skipped time (clocks
 * forward) uses the offset from before the change.
 */
function zonedWallToUtc(y: number, m: number, d: number, h: number, mi: number, tz: string): number {
  const wall = Date.UTC(y, m, d, h, mi);
  const HALF_DAY = 12 * 3_600_000;
  const before = wall - tzOffsetMs(wall - HALF_DAY, tz);
  const after = wall - tzOffsetMs(wall + HALF_DAY, tz);
  const valid = (t: number) => t + tzOffsetMs(t, tz) === wall;
  if (valid(before)) return before;
  if (valid(after)) return after;
  return before;
}

/**
 * Next discovery run: every `intervalHours` on a grid anchored at `preferredTime` ("HH:MM[:SS]")
 * in `tz`. Mirrors backend `discovery_schedule.next_run_after`.
 */
export function nextRunAfter(now: Date, intervalHours: number, preferredTime: string, tz: string): Date | null {
  try {
    const [h, mi] = preferredTime.split(":").map(Number);
    const local = new Date(now.getTime() + tzOffsetMs(now.getTime(), tz));
    const [y, m, d] = [local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate()];
    let best: number | null = null;
    for (const off of [-1, 0, 1]) {
      for (let k = 0; k < 24 / intervalHours; k++) {
        const total = h * 60 + mi + k * intervalHours * 60;
        const t = zonedWallToUtc(y, m, d + off, Math.floor(total / 60), total % 60, tz);
        if (t > now.getTime() && (best === null || t < best)) best = t;
      }
    }
    return best === null ? null : new Date(best);
  } catch {
    return null; // unknown timezone
  }
}

/** A date/time shown in a specific timezone, with its abbreviation (e.g. "Wed, Nov 18, 2:00 PM EST"). */
export function formatInZone(date: Date | string | null, tz: string): string | null {
  if (!date) return null;
  try {
    return new Date(date).toLocaleString("en", {
      timeZone: tz, weekday: "short", month: "short", day: "numeric", hour: "numeric",
      minute: "2-digit", timeZoneName: "short",
    });
  } catch {
    return formatDateTime(typeof date === "string" ? date : date.toISOString());
  }
}

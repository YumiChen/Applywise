"use client";

import { useRouter } from "next/navigation";
import { type ReactNode, useId, useMemo, useRef, useState } from "react";
import { Form, Switch } from "react-aria-components";

import { ConfirmDialog, WORKFLOW_RESET_MESSAGE } from "@/components/confirm-dialog";
import {
  Checkbox,
  CheckboxGroupField,
  ComboBoxField,
  LineField,
  ListTextField,
  RadioGroupField,
  SelectField,
  SliderField,
  TagPickerField,
  TextAreaField,
  TimeInputField,
} from "@/components/fields";
import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";
import {
  COUNTRY_CODES,
  CRITERION_LABELS,
  CURRENCIES,
  EMPLOYMENT_TYPES,
  SENIORITY,
  WORK_MODES,
  countryName,
  formatInZone,
  nextRunAfter,
} from "@/lib/job-labels";
import type { Criterion, DiscoverySchedule, JobCriteria, JobPreferences } from "@/lib/types";

const EMPTY: JobCriteria = {
  desired_titles: [],
  seniority_levels: [],
  employment_types: [],
  industries: [],
  countries: [],
  cities: [],
  willing_to_relocate: false,
  work_modes: [],
  salary: { minimum: null, maximum: null, currency: "USD" },
  required_skills: [],
  preferred_skills: [],
  excluded_companies: [],
  other_requirements: "",
  mandatory: [],
};

const STEPS = ["Role", "Location & work mode", "Pay & skills", "Matching & schedule"] as const;

const INTERVALS = [
  { value: "3", label: "Every 3 hours" },
  { value: "6", label: "Every 6 hours" },
  { value: "12", label: "Every 12 hours" },
  { value: "24", label: "Once a day" },
];

const COUNTRY_OPTIONS = COUNTRY_CODES.map((c) => ({ value: c, label: countryName(c) })).sort(
  (a, b) => a.label.localeCompare(b.label),
);

function timezoneOptions(): { value: string; label: string }[] {
  const zones: string[] =
    typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : ["UTC"];
  if (!zones.includes("UTC")) zones.unshift("UTC");
  return zones.map((z) => ({ value: z, label: z.replaceAll("_", " ") }));
}

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

/** The must-have toggle shown next to a preference group. */
function MustHave({
  criterion,
  criteria,
  setCriteria,
  hasValue,
}: {
  criterion: Criterion;
  criteria: JobCriteria;
  setCriteria: (c: JobCriteria) => void;
  hasValue: boolean;
}) {
  const on = criteria.mandatory.includes(criterion);
  const reasonId = useId();
  return (
    <>
    <Switch
      className="mandatory-switch"
      isSelected={on && hasValue}
      isDisabled={!hasValue}
      onChange={(v) =>
        setCriteria({
          ...criteria,
          mandatory: v
            ? [...criteria.mandatory, criterion]
            : criteria.mandatory.filter((m) => m !== criterion),
        })
      }
      aria-label={`${CRITERION_LABELS[criterion]} is a must-have`}
      aria-describedby={hasValue ? undefined : reasonId}
    >
      <span className="switch-track" aria-hidden="true" />
      Must-have
    </Switch>
    {!hasValue && (
      <span id={reasonId} className="visually-hidden">
        Choose at least one option for {CRITERION_LABELS[criterion].toLowerCase()} first.
      </span>
    )}
    </>
  );
}

/** Must-haves only count when the group has values (the server enforces the same rule). */
function effectiveMandatory(c: JobCriteria): Criterion[] {
  const has: Record<Criterion, boolean> = {
    titles: c.desired_titles.length > 0,
    seniority: c.seniority_levels.length > 0,
    employment_type: c.employment_types.length > 0,
    industries: c.industries.length > 0,
    location: c.countries.length > 0 || c.cities.length > 0,
    work_mode: c.work_modes.length > 0,
    salary: c.salary.minimum != null,
    required_skills: c.required_skills.length > 0,
  };
  return c.mandatory.filter((m) => has[m]);
}

function toInt(text: string): number | null {
  const digits = text.replace(/[^\d]/g, "");
  return digits ? Math.min(Number(digits), 100_000_000) : null;
}

export function PreferencesWizard({ initial }: { initial: JobPreferences }) {
  const router = useRouter();
  const firstSetup = !initial.configured;
  const [step, setStep] = useState(0);
  const [criteria, setCriteria] = useState<JobCriteria>(initial.criteria ?? EMPTY);
  const [threshold, setThreshold] = useState(initial.minimum_match_score);
  const [schedule, setSchedule] = useState<DiscoverySchedule>(
    firstSetup ? { ...initial.schedule, timezone: browserTimezone() } : initial.schedule,
  );
  const [salaryMin, setSalaryMin] = useState(criteria.salary.minimum?.toString() ?? "");
  const [salaryMax, setSalaryMax] = useState(criteria.salary.maximum?.toString() ?? "");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const zones = useMemo(timezoneOptions, []);

  const scheduleChanged =
    schedule.interval_hours !== initial.schedule.interval_hours ||
    schedule.preferred_time.slice(0, 5) !== initial.schedule.preferred_time.slice(0, 5) ||
    schedule.timezone !== initial.schedule.timezone;
  const previewNextRun = nextRunAfter(
    new Date(),
    schedule.interval_hours,
    schedule.preferred_time,
    schedule.timezone,
  );

  const set = <K extends keyof JobCriteria>(key: K, value: JobCriteria[K]) =>
    setCriteria((c) => ({ ...c, [key]: value }));

  function goTo(i: number) {
    setStep(i);
    setError(null);
    // Move focus to the new step's heading so keyboard and screen-reader users follow along.
    requestAnimationFrame(() => headingRef.current?.focus());
  }

  function payload(confirm: boolean) {
    const c: JobCriteria = {
      ...criteria,
      salary: { ...criteria.salary, minimum: toInt(salaryMin), maximum: toInt(salaryMax) },
    };
    return {
      criteria: { ...c, mandatory: effectiveMandatory(c) },
      minimum_match_score: threshold,
      schedule,
      confirm_workflow_reset: confirm,
    };
  }

  async function save(confirm = false) {
    if (criteria.desired_titles.length === 0) {
      goTo(0);
      setError("Add at least one job title you're looking for.");
      return;
    }
    const min = toInt(salaryMin);
    const max = toInt(salaryMax);
    if (min != null && max != null && max < min) {
      goTo(2);
      setError("Maximum salary must be at least the minimum.");
      return;
    }
    setPending(true);
    setError(null);
    try {
      await api<JobPreferences>("/preferences", { method: "PUT", body: payload(confirm) });
      setConfirmOpen(false);
      toast(firstSetup ? "Preferences saved. Finding jobs for you…" : "Preferences saved");
      if (firstSetup) router.push("/jobs");
      else router.refresh();
    } catch (e) {
      if (e instanceof ApiError && e.code === "confirmation_required") {
        setConfirmOpen(true);
      } else {
        setConfirmOpen(false);
        setError(e instanceof ApiError ? e.message : "Could not save your preferences.");
      }
    } finally {
      setPending(false);
    }
  }

  const has = {
    titles: criteria.desired_titles.length > 0,
    seniority: criteria.seniority_levels.length > 0,
    employment_type: criteria.employment_types.length > 0,
    industries: criteria.industries.length > 0,
    location: criteria.countries.length > 0 || criteria.cities.length > 0,
    work_mode: criteria.work_modes.length > 0,
    salary: toInt(salaryMin) != null,
    required_skills: criteria.required_skills.length > 0,
  };
  const must = (c: Criterion) => (
    <MustHave criterion={c} criteria={criteria} setCriteria={setCriteria} hasValue={has[c]} />
  );

  const panels: ReactNode[] = [
    <>
      <ListTextField
        label="Desired job titles"
        headerExtra={must("titles")}
        separator="comma"
        rows={2}
        value={criteria.desired_titles}
        onChange={(v) => set("desired_titles", v)}
        description="Comma-separated, e.g. Backend Engineer, Python Developer. Required."
      />
      <CheckboxGroupField
        label="Seniority"
        options={SENIORITY}
        value={criteria.seniority_levels}
        onChange={(v) => set("seniority_levels", v)}
        headerExtra={must("seniority")}
      />
      <CheckboxGroupField
        label="Employment type"
        options={EMPLOYMENT_TYPES}
        value={criteria.employment_types}
        onChange={(v) => set("employment_types", v)}
        headerExtra={must("employment_type")}
      />
      <ListTextField
        label="Industries"
        headerExtra={must("industries")}
        separator="comma"
        rows={2}
        value={criteria.industries}
        onChange={(v) => set("industries", v)}
        description="Optional, e.g. Fintech, Healthcare. Listings rarely state an industry, so this only adds a small boost."
      />
    </>,
    <>
      <TagPickerField
        label="Countries you can work in"
        options={COUNTRY_OPTIONS}
        value={criteria.countries}
        onChange={(v) => set("countries", v)}
        headerExtra={must("location")}
        description="Countries you're authorized to work in and would work from. Also applies to remote jobs, which usually hire only in certain countries. Leave empty for anywhere."
      />
      <ListTextField
        label="Cities"
        separator="comma"
        rows={2}
        value={criteria.cities}
        onChange={(v) => set("cities", v)}
        description="Optional, comma-separated. A job in one of these cities scores highest for location."
      />
      <div className="field">
        <Checkbox
          isSelected={criteria.willing_to_relocate}
          onChange={(v) => set("willing_to_relocate", v)}
        >
          I&apos;m willing to relocate
        </Checkbox>
      </div>
      <CheckboxGroupField
        label="Work mode"
        options={WORK_MODES}
        value={criteria.work_modes}
        onChange={(v) => set("work_modes", v)}
        headerExtra={must("work_mode")}
        description="Remote jobs ignore your location preference when Remote is selected here."
      />
    </>,
    <>
      <div className="field-head">
        <h3 className="subhead">Salary (per year)</h3>
        {must("salary")}
      </div>
      <div className="grid-2">
        <LineField
          label="Minimum"
          value={salaryMin}
          onChange={setSalaryMin}
          placeholder="e.g. 120000"
        />
        <LineField
          label="Maximum (optional)"
          value={salaryMax}
          onChange={setSalaryMax}
          placeholder="Leave empty for no maximum"
        />
      </div>
      <SelectField
        label="Currency"
        options={CURRENCIES}
        value={criteria.salary.currency}
        onChange={(v) => v && set("salary", { ...criteria.salary, currency: v })}
        description="Hourly and monthly pay in listings is converted to a yearly figure. Listings in another currency aren't compared."
      />
      <ListTextField
        label="Required skills"
        headerExtra={must("required_skills")}
        separator="comma"
        rows={2}
        value={criteria.required_skills}
        onChange={(v) => set("required_skills", v)}
        description="Skills the job should involve, e.g. Python, PostgreSQL."
      />
      <ListTextField
        label="Preferred skills"
        separator="comma"
        rows={2}
        value={criteria.preferred_skills}
        onChange={(v) => set("preferred_skills", v)}
        description="Nice to have. Jobs that use them get a small boost."
      />
      <ListTextField
        label="Excluded companies"
        separator="comma"
        rows={2}
        value={criteria.excluded_companies}
        onChange={(v) => set("excluded_companies", v)}
        description="Jobs from these companies are never shown."
      />
      <TextAreaField
        label="Other requirements"
        value={criteria.other_requirements}
        onChange={(v) => set("other_requirements", v)}
        rows={3}
        description="Free text, e.g. 'visa sponsorship', 'small team'. Used to judge overall similarity only, never as a hard filter."
      />
    </>,
    <>
      <SliderField
        label="Minimum match score"
        value={threshold}
        onChange={setThreshold}
        description={
          <>
            Jobs scoring below <strong>{threshold}</strong> are hidden from Discover Jobs and your
            review queue, not just ranked lower. Changing this applies immediately, with no
            re-scoring needed.
          </>
        }
      />
      <h3 className="subhead">Discovery schedule</h3>
      <RadioGroupField
        label="Look for new jobs"
        options={INTERVALS}
        value={String(schedule.interval_hours)}
        onChange={(v) =>
          setSchedule({ ...schedule, interval_hours: Number(v) as DiscoverySchedule["interval_hours"] })
        }
      />
      <div className="grid-2">
        <TimeInputField
          label="Starting at"
          value={schedule.preferred_time}
          onChange={(v) => setSchedule({ ...schedule, preferred_time: v })}
          description="Runs repeat from this time through the day."
        />
        <ComboBoxField
          label="Timezone"
          options={zones}
          value={schedule.timezone}
          onChange={(v) => setSchedule({ ...schedule, timezone: v })}
        />
      </div>
      <p className="meta" role="status">
        {scheduleChanged || !initial.next_discovery_at
          ? `Next run once you save: ${formatInZone(previewNextRun, schedule.timezone) ?? "—"}`
          : `Next scheduled run: ${formatInZone(initial.next_discovery_at, schedule.timezone)}`}
        {initial.last_discovery_at &&
          ` · Last run: ${formatInZone(initial.last_discovery_at, schedule.timezone)}`}
      </p>
    </>,
  ];

  const last = step === STEPS.length - 1;
  return (
    <section className="card" aria-labelledby="pref-step-heading">
      <nav aria-label="Preference steps">
        <ol className="stepper">
          {STEPS.map((label, i) => (
            <li key={label}>
              <button
                type="button"
                aria-current={i === step ? "step" : undefined}
                onClick={() => goTo(i)}
              >
                <span className="step-num" aria-hidden="true">
                  {i + 1}
                </span>
                {label}
              </button>
            </li>
          ))}
        </ol>
      </nav>
      <Form
        onSubmit={(e) => {
          e.preventDefault();
          if (pending) return;
          if (last || !firstSetup) void save();
          else goTo(step + 1);
        }}
      >
        <h2 id="pref-step-heading" ref={headingRef} tabIndex={-1} className="job-title">
          <span className="visually-hidden">
            Step {step + 1} of {STEPS.length}:{" "}
          </span>
          {STEPS[step]}
        </h2>
        <div className="stack" style={{ gap: 0, marginTop: "1rem" }}>
          {panels[step]}
        </div>
        {error && (
          <div className="alert alert--error" role="alert">
            {error}
          </div>
        )}
        <div className="sticky-actions row">
          {step > 0 && <Button onPress={() => goTo(step - 1)}>Back</Button>}
          <span className="spacer" />
          {!last && (
            <Button
              variant={firstSetup ? "primary" : "default"}
              onPress={() => goTo(step + 1)}
            >
              Next
            </Button>
          )}
          {(last || !firstSetup) && (
            <Button type="submit" variant="primary" isDisabled={pending} disabledReason="Saving your preferences.">
              {pending ? "Saving…" : firstSetup ? "Save and find jobs" : "Save preferences"}
            </Button>
          )}
        </div>
      </Form>
      <ConfirmDialog
        isOpen={confirmOpen}
        onOpenChange={setConfirmOpen}
        title="Update your job preferences?"
        message={WORKFLOW_RESET_MESSAGE}
        confirmLabel="Update and re-match"
        pending={pending}
        onConfirm={() => void save(true)}
      />
    </section>
  );
}

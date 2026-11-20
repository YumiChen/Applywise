# ApplyWise — Implementation Plan

Self-hosted, multi-user, **review-first** AI job discovery and application preparation
platform. This document is the working plan; it is updated as milestones land.

## Guiding rules (non-negotiable)

1. **Review mode only.** No automatic/unattended application mode is implemented or exposed.
   Service boundaries stay extensible, nothing more.
2. **Four human approval gates**, each recorded with a timestamp on the application record:
   job selection → tailored-resume approval → application review → final submission confirmation.
3. **No fabrication.** Resume extraction, tailoring and answer generation never invent facts.
   Tailored output is validated against source data; unsupported claims are flagged.
4. **Minimum match score is a server-side visibility rule.** Jobs below the user's threshold
   are never returned by discovery/review endpoints.
5. **Secrets never reach the browser.** No CDP URLs, provider keys or Live View URLs in
   frontend bundles, `NEXT_PUBLIC_*`, logs or ordinary DB columns.
6. **Protected characteristics never feed matching.** Demographic data is optional, encrypted,
   and disclosed only with explicit per-application authorization.

## Repository structure

```
applywise/
├── backend/                     FastAPI + SQLAlchemy 2 + Alembic + Celery
│   ├── app/
│   │   ├── main.py              app factory, middleware, routers
│   │   ├── config.py            pydantic-settings (env-driven)
│   │   ├── database.py          async engine/session, explicit transactions
│   │   ├── logging.py           structured JSON logging with secret redaction
│   │   ├── api/                 routers (auth, users, resumes, preferences, jobs, …)
│   │   ├── models/              SQLAlchemy models
│   │   ├── schemas/             Pydantic request/response contracts
│   │   ├── repositories/        user-scoped data access
│   │   ├── services/            business logic (auth, resume, matching, browser_use, llm, …)
│   │   ├── agents/              LangChain agents (application, question answering)
│   │   ├── workers/             Celery app, tasks, beat schedule
│   │   └── utils/               security helpers, rate limiting, email
│   ├── migrations/              Alembic
│   └── tests/                   unit + integration (Postgres via docker, mocked externals)
├── frontend/                    Next.js App Router (RSC) + TypeScript + React Aria Components
│   ├── src/app/                 routes: (auth) login/verify, (app) dashboard, …
│   ├── src/app/api/[...path]/   runtime proxy to backend (same-origin cookies)
│   ├── src/components/          RAC-based UI primitives
│   └── src/lib/                 server-side API client, session helpers
├── deploy/
│   ├── base/                    namespace, deployments, services, statefulset, configmaps,
│   │                            migration Job, network policies, RBAC, example ingress
│   └── overlays/{development,production}/
├── docs/                        plan, deployment/operations guide
├── docker-compose.yml           optional local-dev convenience only
└── README.md
```

## Architecture

```
Browser ──HTTPS──> Ingress ──> frontend (Next.js, RSC)
                                  │  /api/* runtime proxy (forwards cookies)
                                  ▼
                               backend (FastAPI) ──> PostgreSQL (StatefulSet, PVC, internal)
                                  │       │
                                  │       └──> Redis (internal) <── Celery worker(s) / beat
                                  │                                   │
                                  └── SSE events (persisted in job_events)   ├─> Hugging Face datasets
                                                                      ├─> LLM provider (OpenAI)
                                                                      └─> Browser Use Cloud (external)
```

* The frontend talks to the backend only through its own `/api/*` route-handler proxy, so session
  cookies are first-party, `HttpOnly`, `Secure`, `SameSite=Lax`, and the backend URL is runtime config.
* Long-running work (ingestion, matching, extraction, tailoring, browser sessions, email) runs in
  Celery on dedicated queues: `ingestion`, `matching`, `applications`, `browser_cleanup`, `notifications`.
* Real-time updates use SSE backed by persisted `job_events`, so clients recover after reconnect.

## Milestones

### M1 — Infrastructure & authentication ✅
* Backend scaffolding: config, async DB, structured logging with redaction, health/readiness probes.
* Models + migration: `users`, `magic_link_tokens`, `user_sessions`, `audit_events`.
* Passwordless magic links: hashed (SHA-256), single-use, 15-min tokens; consumed via **POST** only
  (email link scanners can't burn tokens); accounts self-provisioned on first verified login
  (optional `ALLOWED_EMAIL_DOMAINS` / `ALLOWED_EMAILS` allowlist for private instances).
* Anti-enumeration: identical response + async email dispatch via Celery regardless of account state.
* Redis rate limiting per IP and per email hash.
* Opaque session tokens (hashed in DB), absolute + idle expiry, logout, revoke one / revoke all.
* CSRF: double-submit token (`aw_csrf` cookie + `X-CSRF-Token` header) on all unsafe methods.
* `get_current_user` dependency; all user-owned queries go through user-scoped repositories.
* Frontend: login, verify, protected app shell, dashboard, settings (sessions/logout).
* Celery worker + beat (purges expired tokens/sessions).
* Kustomize base + dev/prod overlays, migration Job, NetworkPolicies, docs.
* Tests: token lifecycle, enumeration resistance, rate limits, session expiry/revocation, CSRF,
  user isolation.

### M2 — Career profile ✅
* Any LLM provider (OpenAI, Anthropic, Gemini, OpenAI-compatible incl. Ollama/OpenRouter), with a
  per-task model choice via env/ConfigMap and keys via Secret (`docs/llm-configuration.md`).
* Deterministic grounding validator flags extracted items absent from the source text.
* Approval lifecycle: draft → approved (immutable) → superseded; one active resume; changing the
  active resume requires confirmation and calls `on_career_profile_changed` (extended in M3+).
* File storage abstraction (`LocalStorage`, `S3Storage` interface) on a PVC.
* Upload validation: size limit, extension + magic-byte MIME sniffing (PDF/DOCX/TXT).
* Text extraction (`pypdf`, `python-docx`), LLM structured extraction via LangChain
  `with_structured_output` into a Pydantic `StructuredResume`; prompt versions stored.
* Resume versions: master resumes, active selection, delete, original file preserved.
* Manual structured editor; `user_profiles` + `application_answers` (sensitive fields
  encrypted with Fernet, "Prefer not to answer" supported, never inferred).

### M3 — Job discovery ✅ (also delivered M4's job cards and reviews)
Delivered notes:
* Demand-filtered shared catalog: rows are kept only if they match some user's titles/required
  skills (and must-have location). Backfill on first save/changed preferences; hourly import of
  new dataset builds; `ingestion_runs` records each run.
* Country resolved from the location text before the dataset's `country` column (which is
  sometimes the scraper's region); bare "$" follows the job's country (CAD, AUD, …).
* Scoring is versioned (`SCORING_VERSION`); the scheduler re-scores outdated matches in place.
* Job cards, disclosure, shortlist/reject/select and `job_reviews` shipped here; selection only
  records intent (tailoring starts in M4).

Original plan:
* Inspect `feder-cr/jobs` schema; fixed field mapping in `HuggingFaceJobsSource` adapter
  behind a `JobSource` protocol.
* Upsert on `(source, source_job_id)` unique constraint; `last_imported_at`, `source_updated_at`,
  conservative `availability_status` (default `unknown`/`stale`, never assumed `open`).
* Shared catalog ingestion (once, not per user) on Celery Beat; per-user interval/time/timezone
  drives per-user matching of newly imported jobs.
* Preferences wizard (mandatory vs flexible), minimum match score.
* Matching engine: deterministic dimension scorers (skills, title, seniority, salary, location,
  work mode, employment type, education, industry, experience) + embedding similarity, weighted;
  hard-mandatory failures cap the score; an optional LLM decision model
  (`LLM_MODEL_MATCH_SCORING`) adds a fit score from the full job description for the top matches.
* Server-side threshold filter in the discovery query; recalculation on resume/preference change.

### M4 — Application management ✅
Delivered notes:
* `applications` (one in-progress per user+job via partial unique index; cancelled kept as history)
  and append-only `job_events` (monotonic ids; back the SSE stream since M5). Transitions are a closed
  table in `app/models/application.py`; every change goes through `transition()`.
* Tailoring = LLM *plan* applied to the master in code (`app/services/tailoring.py`), grounded
  against the master's text; hard warnings need explicit acknowledgment at approval.
* Tailored resumes reuse `resumes` (`resume_kind=job_tailored`); master-only endpoints refuse them.
* Workflow reset now cancels in-progress applications. Live updates use polling for now; SSE
  arrives with browser sessions in M5.

Original plan:
* ~~Job cards~~ and ~~`job_reviews`~~ shipped in M3 (rejected jobs reappear only if the listing
  text changes).
* Selection → per-job tailoring task; diff view vs master; edit → new version; approve → immutable.
* Application records with explicit status state machine and `job_events` history.

### M5 — Browser automation ✅
Delivered notes (2026-11-19):
* Built against Browser Use Cloud **API v4** (verified 2026-11-19): `POST /runs` (task, model,
  sessionId, keepAlive, outputSchema, maxCostUsd), `GET /runs/{id}/status|events`, `POST
  /runs/{id}/cancel`, `DELETE /sessions/{id}`, `PATCH /browsers/{id}` stop. V4 has **no
  pause/resume**: "take control" cancels the run (the browser stays open for keep-alive) and
  "hand back" starts a follow-up run in the same session. Live View URL comes from the run's
  `browser.ready` event; it is interactive by default, so the UI makes it inert until the user
  takes control.
* `browser_sessions` table: `status` (active/ended) + `control` (resuming/ai/waiting/user,
  closed transition table in `app/models/browser_session.py`). Application statuses `filling`
  and `form_filled`; closing the browser returns the application to `ready`.
* Worker: `advance_browser_session` on a dedicated `browser` queue, self-rescheduling with one
  polling chain per session (Redis key); per-application advisory lock; per-minute
  `reconcile_browser_sessions`. Code: `app/services/browser/`.
* Agent output is a JSON-schema report (outcome, filled fields, unanswered questions) — the
  unanswered questions are M6's input.
* Added 2026-11-19: tailored resume PDF (fpdf2, `app/utils/pdf.py`) uploaded to a per-session
  Browser Use workspace (`POST /workspaces`, `POST /workspaces/{id}/files/upload` + presigned
  PUT, `workspaceId` + `attachedFileIds` on runs; files deleted, then workspace archived, when
  the browser closes); cover letters on demand (`needs_cover_letter` outcome → `write_cover_letter`
  task, `LLM_MODEL_COVER_LETTER`, per-user `review_cover_letters` setting, default on); closed
  jobs (`job_closed` outcome → job marked expired, browser closed, application cancelled with
  reason `job_closed`; Jobs → Closed tab, Applications → Closed section).
* Added 2026-11-19 (user settings): `accept_application_consents` (default on: tick terms /
  privacy / data-processing consents, never marketing), `fill_cover_letters` (default on),
  `auto_submit_applications` (default **off**, opt-in with confirmation): the agent submits only
  a complete form, once, and reports the confirmation; status `submitted` (terminal, never
  cancelled by unselecting the job or profile changes). M7's review page and submission
  verification still apply to users who submit themselves.
* Added 2026-11-19 (job links): `job_links` table (per user, unique by sha256 of the normalized
  URL, the same id the dataset adapter uses), `app/services/job_link_reader.py` (Greenhouse /
  SmartRecruiters APIs, JSON-LD JobPosting, AI fallback via `LLM_MODEL_JOB_EXTRACTION`; SSRF
  guard on every request and redirect), `app/services/job_link_service.py`, Celery
  `read_job_link` (default queue; lost reads re-queued by `requeue_stuck_tailoring`). Discovery
  visibility: current-cycle match AND (above threshold and not excluded, OR linked by the user);
  matching runs always include linked jobs. Hand-entered jobs use source `link:manual` with a
  per-user id so they never leak to other users.
* Not done / follow-ups: PDFs use a Latin-1 font (non-Latin names render as "?"); a job the
  agent reports closed is marked expired for every user (other users' open applications for it
  are left alone); orphans at the provider that we never recorded (crash between
  `POST /runs` and the DB write) are bounded by keep-alive and the per-run spend cap, not
  listed and stopped; Browser Use webhooks aren't documented for V4, so status is polled.

Original plan:
* Decided 2026-11-19: Browser Use Cloud (hosted), model via `BROWSER_USE_MODEL` from their
  supported list, key via `BROWSER_USE_API_KEY` Secret; self-hosted can be added behind the
  same protocol later.
* `BrowserProvider` protocol; `BrowserUseCloudProvider` built against the verified current
  Browser Use Cloud SDK/API (sessions, live URL, stop). Secrets kept in Redis with TTL, encrypted.
* Authenticated Live View page via backend-authorized short-lived access.
* Control state machine (AI / user / waiting / resuming); agent never acts while user controls.
* Reconciliation task for orphaned sessions; one active task per application (DB advisory lock).

### M6 — Dynamic questions
* Unanswered-question extraction, `application_questions` + answers, dynamic form page,
  magic-wand drafts (never for legal/eligibility/demographic questions), partial saves, resume.

### M7 — Review & submission safeguards
* Full review page, explicit final confirmation dialog, idempotency key per application,
  submission verification, audit trail of all approvals.

### M8 — Production hardening
* Security review, backup/restore CronJob, worker recovery, performance, data export/deletion.

## Testing strategy
* Unit: pure services (token logic, scoring, normalization, state transitions).
* Integration: FastAPI app against real Postgres (docker) with fakeredis; LLM/Browser Use/HF mocked.
* E2E: Playwright against the compose stack with mocked external providers (added from M2).
* No real employer accounts, no real submissions in automated tests.

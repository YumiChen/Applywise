# ApplyWise

A self-hosted, multi-user platform for AI-assisted **job discovery** and **human-reviewed application
preparation**. ApplyWise finds and ranks jobs for you and helps prepare each application. You
approve every job, every tailored resume, and every submission. Nothing is ever submitted unattended.

> **Status: Milestones 1–5 of 8 complete** (infrastructure, authentication, career profile, job
> discovery and review, applications with tailored resumes, AI form filling in a cloud browser).
> See [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md) for the roadmap.

| Layer    | Technology                                                                                                      |
| -------- | --------------------------------------------------------------------------------------------------------------- |
| Frontend | Next.js 15 App Router (React Server Components), TypeScript, React Aria Components                              |
| Backend  | Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic                                                   |
| Jobs     | Celery + Redis (queues: `default`, `ingestion`, `matching`, `applications`, `browser`, `browser_cleanup`, `notifications`) |
| Data     | PostgreSQL 17                                                                                                   |
| Deploy   | Kubernetes + Kustomize (`job-platform` namespace)                                                               |

## What works today

### Milestone 1: infrastructure and sign-in

- **Passwordless sign-in with email magic links.** Accounts are created on first verified login.
  An optional domain or address allowlist covers private instances.
  - 256-bit tokens. Only an HMAC is stored. Links are single-use and expire after 15 minutes.
    Using one link retires the user's other outstanding links.
  - The token is in the URL **fragment** (never sent to servers or logged) and is consumed only by
    an explicit **POST**, so email link scanners can't burn it.
  - No account enumeration: every address gets an identical response, and email goes out
    asynchronously through Celery.
  - Redis rate limits per IP and per email address.
- **Server-side sessions** in `HttpOnly`, `Secure`, `SameSite=Lax` cookies, with absolute (14-day)
  and idle (48-hour) expiry. Includes logout, a per-device session list, revoking one session, and
  "sign out everywhere else".
- **CSRF protection** with a session-bound double-submit token on every unsafe request, plus an
  Origin check that also blocks login CSRF.
- **User isolation**: every user-owned query is scoped to the authenticated user, with tests.
- **Audit log** of logins, logouts, and revocations. Structured JSON logs redact tokens, cookies,
  secrets, and emails.
- **Frontend**: login, verify, protected app shell, dashboard, and settings (session management).
  Built with React Aria (accessible forms, dialogs, toasts) and supports light and dark themes,
  keyboard navigation, and loading, error, and empty states.
- **Kubernetes**: Kustomize base plus development and production overlays, an explicit migration
  Job, schema-gated app pods, NetworkPolicies, Pod Security `restricted`, and token-less
  ServiceAccounts. Postgres runs as a StatefulSet with a PVC. Redis and Postgres are internal only.

### Milestone 2: career profile

- **Resume upload** (PDF, DOCX, TXT; size and page limits; files are checked by their content
  rather than their name). The original file is kept and can be downloaded.
- **AI extraction into structured data** (contact, experience, education, skills, certifications,
  languages, projects). It uses **any LLM provider you configure**: OpenAI, Anthropic, Gemini, or
  any OpenAI-compatible server such as Ollama or OpenRouter. Each task can use its own model. See
  [docs/llm-configuration.md](docs/llm-configuration.md). AI is optional: without a model,
  resumes are entered manually.
- **No-fabrication checks.** Every extracted item is compared deterministically against the
  original text. Anything not found (a skill, employer, date or metric) is flagged inline for the
  user to fix or confirm.
- **Review-first resume lifecycle.** Each resume is a draft until the user approves it; approved
  versions are immutable ("edit as new version"), and the user chooses the active resume.
  Replacing the active resume asks for confirmation, because it resets in-progress automation
  (this hook is used from milestone 3 on). Resumes can be deleted, except the active one.
- **Manual entry** with the same structured editor.
- **Personal details** (name, pronouns, contact, links).
- **Application answers**: work eligibility, availability, links, voluntary self-identification and
  custom questions. Answers are encrypted at rest (Fernet, key rotation supported), and every
  question allows "Prefer not to answer". Protected characteristics carry a per-answer sharing
  policy (ask each time, always, or never) and are never inferred or used for matching.
- **Background extraction** on Celery, with retries and recovery of stuck jobs. Each LLM call's
  metadata (model, latency, tokens, status) is recorded, but prompts and content are not.

### Milestone 3: job preferences, discovery and review

- **Preferences wizard** (role, location and work mode, pay and skills, matching and schedule).
  Each group can be a **must-have** or flexible. Protected characteristics are not accepted as
  preferences at all.
- **Minimum match score (0–100)**, enforced **server-side** in every discovery query: jobs below it
  are hidden from lists, counts, details and review actions, not merely ranked lower. Changing it
  applies instantly without re-scoring.
- **One shared job catalog** imported from the Hugging Face dataset
  [`feder-cr/jobs`](https://huggingface.co/datasets/feder-cr/jobs) with `datasets` (streamed, never
  downloaded per user). Only listings that match *someone's* preferences are kept. Imports are
  idempotent (unique on `(source, source_job_id)`; the ID is a hash of the normalized listing URL,
  since the dataset has no stable ID column) and keep provenance (build, file, raw country), with
  `last_imported_at` / `source_updated_at`. Availability is conservative: `unknown` until proven
  otherwise, `stale` after 30 days. Application links are only ever the source URL.
- **Matching** combines deterministic rules (title, seniority, employment type, work mode,
  location (remote roles included: where the employer hires, from the listing's stated
  restrictions, regions or country), salary with hour/month → year conversion, experience years, education, industry,
  excluded companies), structured features extracted from the listing, and semantic similarity
  (built-in TF-IDF, or embeddings via `EMBEDDING_MODEL`). Unknowns are left out rather than
  guessed; a failed must-have caps the score at 39. An optional **decision model**
  (`LLM_MODEL_MATCH_SCORING`) then reads the full job description of each run's best matches
  (`MATCH_AI_SCORES_PER_RUN`, default 25) and adds an AI fit score (weight 0.40) to the overall
  score. Output: overall score, per-dimension scores and a recommendation
  (excellent / strong / potential / weak / not recommended).
- **Discovery schedule** per user (every 3/6/12/24 h from a preferred time, in their timezone,
  DST-safe) via Celery Beat, plus "Find new jobs now" (rate limited). Each run scores only newly
  imported jobs; duplicates of the same listing are collapsed.
- **Matching cycles.** Changing preferences or the active resume shows the confirmation modal,
  starts a new cycle, hides the old cycle's matches immediately, and re-scores. Changing the
  scoring engine (`SCORING_VERSION`) re-scores existing matches in place.
- **Discover Jobs** page: To review / Shortlisted / Selected / Rejected / Applied / Closed tabs with counts, sorting,
  and cards showing title, company, location, salary, employment type, work mode, posted date,
  match score and a faithful excerpt ("No description provided" when missing).
  An accessible disclosure reveals the full description and score breakdown in place (the list
  keeps your position; focus moves sensibly after actions). **Select to apply** and **Already
  applied** are on every card in To review and Shortlisted. "Already applied" records that you
  applied outside ApplyWise (`job_reviews.decision = 'applied'`, `applied_elsewhere = true`) and
  moves the job to **Applied**, which also lists jobs whose application was submitted. Jobs you
  shortlisted, selected or applied for stay listed even if you raise your minimum score or
  change preferences. "Open original listing" appears only when a real URL exists.
- **Add jobs from links** (Jobs page): paste up to 20 posting links and choose **To review**
  (scored, then shown for review) or **Shortlisted**. Each link is read in the background:
  Greenhouse and SmartRecruiters through their public APIs, other pages (Lever, Ashby, Workday,
  most careers sites) from their schema.org `JobPosting` data, and anything else by AI only if
  `LLM_MODEL_JOB_EXTRACTION` (or `LLM_MODEL`) is set. A link already in the catalog reuses that
  job. Pasted jobs are always shown whatever their score, are re-scored in every matching cycle,
  and carry an "Added from link" badge. A closed posting is reported as closed; a page that
  can't be read (sign-in walls such as LinkedIn) can be completed by hand, and those details
  are private to you. The server only fetches public http(s) addresses on ports 80/443.
- **Dashboard**: matching jobs discovered, awaiting review, shortlisted, selected, and the latest
  top matches.

### Milestone 4: applications and tailored resumes

- **Selecting a job starts an application** (approval gate 1). Each application has an explicit
  status state machine (`tailoring_queued → tailoring → resume_review → ready`, plus
  `tailoring_failed` and `cancelled`); every change is recorded in `job_events`, shown as the
  application's history. Gate timestamps (`selected_at`, `resume_approved_at`, and later review
  and submission) live on the record.
- **Tailored resume per job** (`LLM_MODEL_RESUME_TAILORING`). The model proposes a tailoring
  *plan* (headline, summary, reworded bullets, ordering); the resume is assembled from your
  approved master in code, so name, contact details, employers, titles, dates and education can't
  change and skills can only be reordered. The result is checked against the master with the
  grounding validator; invented numbers or facts are flagged and must be fixed or explicitly
  confirmed before approval. The model sees the job and your resume without name/contact details.
  Achievements use as many of the resume's metrics as possible: if the model drops a bullet's
  number, the original bullet is added back. Contact links are listed as web addresses — a link
  stored as its text ("LinkedIn") takes the address behind the hyperlink in your uploaded file.
- **Review page** (`/applications/{id}`): progress through the approval steps, "What changed"
  (line diff against your approved resume), the resume editor, approve (gate 2), revise an
  approved resume as a new version, tailor again with AI or by hand, cancel, and the history.
  Without an AI model, a copy of your resume is prepared for you to tailor yourself.
- **Approved tailored resumes are immutable.** Unselecting a job, or changing your active resume
  or preferences, cancels in-progress applications; their history and resumes are kept, and
  you can start again. A scheduler requeues tailoring lost to a worker crash.

### Milestone 5: filling in the application in a cloud browser

- **"Fill in with AI"** on an application with an approved tailored resume opens a browser in
  [Browser Use Cloud](https://cloud.browser-use.com) (`BROWSER_USE_API_KEY`, model
  `BROWSER_USE_MODEL`). An agent opens the listing, finds the application form and fills it in
  from your profile, saved answers and the tailored resume. It **never submits** unless you turn on
  automatic submission (see below), never creates
  accounts, and never answers voluntary self-identification questions (those
  answers are never sent). Anything it can't answer from your data is listed for you instead
  of guessed.
- **Files.** The tailored resume is rendered as a PDF (also downloadable from the application
  page) and uploaded wherever the form asks for a resume. The files go to a Browser Use
  workspace for that browser only and are deleted when it closes.
- **Cover letters.** If the form has a cover letter field (required or optional), the agent stops and a cover letter is written
  from the tailored resume and the posting (`LLM_MODEL_COVER_LETTER`, or `LLM_MODEL`). By
  default you review and approve it first; turn off **Settings → Review cover letters** to let
  the AI use it right away (a letter citing numbers that aren't in your resume or the posting
  still waits for you). The agent then pastes it, or uploads it as a PDF. Without AI you write
  it yourself on the application page.
- **Consents.** By default the agent ticks the terms / privacy policy consents an application
  needs (never marketing, job alerts or talent pools); turn off **Settings → Accept terms and
  privacy policies when applying** to tick them yourself.
- **Settings → Fill in cover letters** (on by default) turns cover letter writing off entirely.
- **Automatic submission (opt-in).** With **Settings → Submit applications automatically** on
  (off by default; turning it on asks for confirmation), the agent submits a form once it is
  complete: never with a required question unanswered, a sign-in, captcha or payment pending,
  or a consent it may not give. It clicks submit once, reports the employer's confirmation, and
  the application becomes `submitted` (shown under **Applications → Submitted**; it can't be
  cancelled, and unselecting the job leaves it alone). The browser then closes.
- **Mark as submitted.** If you submit an application yourself (in the live browser after "Mark
  as filled", or on the employer's site), **Mark as submitted** on the application page records
  it (`submitted_by = 'user'`), closes the browser and moves it to **Applications → Submitted**.
- **Cover letter safeguard.** With "Fill in cover letters" on, a run that stops with a cover
  letter field left unanswered is treated as asking for one: the letter is written (and
  reviewed, if you chose that) and the AI is sent back to fill it in.
- **Closed jobs.** The agent checks first that the job still takes applications. If the
  employer's site says it's closed, the browser is closed at once (no more fees), the job is
  marked expired and moves to **Jobs → Closed**, and the application to **Applications →
  Closed**.
- **Live View and control.** Watch the browser on the application page (view-only while the AI
  works). **Take control** stops the AI's run at once and lets you use the browser; the AI never
  acts while you're in control. **Hand back to AI** (optionally with a note) continues from the
  page as you left it. **Mark form as filled in** when you finished it yourself. Statuses:
  `ready → filling → form_filled`; when the browser closes (you close it, it's idle past
  `BROWSER_USE_KEEP_ALIVE_SECONDS`, or `BROWSER_SESSION_MAX_MINUTES` is reached), the unsubmitted
  form is gone and the application returns to `ready`. Review and submission come in M7.
- **Live updates** use server-sent events backed by `job_events` (`GET
  /api/v1/applications/{id}/stream`, resumable with `Last-Event-ID`), replacing polling.
- **Secrets.** The Live View URL lets anyone holding it control the browser, so it is kept only
  in Redis (encrypted, expiring with the browser) and handed to the signed-in owner on request
  (`Cache-Control: no-store`); it is never stored in the database, events or logs. The Browser
  Use key stays on the server.
- **Reliability.** One open browser per application (unique index) and one worker at a time per
  application (Postgres advisory lock). A per-minute reconciliation closes idle, over-time and
  orphaned browsers, retries provider shutdowns, and resumes status checks lost to a worker
  restart. Each AI run has a time limit and a cap on its model cost
  (`BROWSER_USE_MAX_COST_USD`).
- **Cost.** Browser Use bills the agent's model tokens per run, plus the browser's time
  (including the keep-alive wait after the AI stops) and its proxy traffic per session. The
  application page shows all three. `BROWSER_USE_PROXY_COUNTRY` picks the proxy country
  (default: Browser Use's, US; `none` turns the proxy off).

## Repository layout

```
backend/     FastAPI app (app/), Alembic migrations, tests
frontend/    Next.js app (src/app), React Aria UI components, same-origin API proxy
deploy/      Kustomize base + overlays (development, production), secrets docs
scripts/     create-secrets.sh
docs/        IMPLEMENTATION_PLAN.md, deployment.md, llm-configuration.md
```

## Local development

Prerequisites: Docker, Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 20+.

```bash
# 1. Datastores (Postgres on localhost:55432, Redis on localhost:56379)
docker compose up -d postgres redis

# 2. Backend
cd backend
cp .env.example .env        # defaults already match the compose datastores; set APP_SECRET,
                            # DATA_ENCRYPTION_KEYS, optionally an AI model (docs/llm-configuration.md)
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
# in another terminal: worker + scheduler in one process (development only).
# No -Q: it consumes every queue (notifications, ingestion, matching, ...). -B runs Celery Beat,
# which starts scheduled job discovery, the hourly catalog import and the stale-listing sweep.
# It prints magic links when EMAIL_BACKEND=console.
cd backend
uv run celery -A app.workers.celery_app worker -B --schedule=/tmp/celerybeat-schedule --loglevel=INFO

# 3. Frontend
cd ../frontend
cp .env.example .env.local  # BACKEND_INTERNAL_URL=http://localhost:8000
npm install
npm run dev                 # http://localhost:3000
```

Or run the whole stack in containers: `docker compose --profile app up --build`. Read sign-in links
with `docker compose logs -f worker`.

API docs (non-production only): http://localhost:8000/api/docs

### Tests and checks

```bash
cd backend
docker compose up -d postgres            # tests use a throwaway applywise_test database
uv run pytest                            # set TEST_DATABASE_URL to override
uv run ruff check . && uv run ruff format --check .

cd ../frontend
npx tsc --noEmit && npm run lint && npm run build   # stop `npm run dev` first: both use .next/
```

Integration tests run against real PostgreSQL (the schema is created by Alembic, so migrations are
tested too) with fakeredis. External services are always mocked.

## Deployment

Kubernetes + Kustomize is the deployment target. **[Full guide: docs/deployment.md](docs/deployment.md)**
covers prerequisites, storage and ingress, secrets, migrations, TLS, upgrades and rollback,
backup and restore, and troubleshooting.

Quick start on a local cluster (kind, minikube, Docker Desktop):

```bash
docker build -t applywise-backend:dev backend && docker build -t applywise-frontend:dev frontend
kind load docker-image applywise-backend:dev applywise-frontend:dev   # if using kind

kubectl kustomize deploy/overlays/development          # validate
kubectl apply -f deploy/base/namespace.yaml
POSTGRES_USER=applywise POSTGRES_PASSWORD=$(openssl rand -hex 24) \
  APP_SECRET=$(openssl rand -hex 32) \
  DATA_ENCRYPTION_KEYS=$(python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())") \
  ./scripts/create-secrets.sh   # add OPENAI_API_KEY=... etc. to enable AI extraction
kubectl apply -k deploy/overlays/development
kubectl apply -k deploy/overlays/development/migrate
kubectl wait --for=condition=complete job/backend-migrate -n job-platform --timeout=300s
kubectl get pods -n job-platform
kubectl rollout status deployment/backend -n job-platform
kubectl port-forward -n job-platform svc/frontend 3000:3000
```

## Configuration

Backend settings are environment variables (see [`backend/.env.example`](backend/.env.example) and
[`deploy/base/config/configmap.yaml`](deploy/base/config/configmap.yaml)). Credentials come only
from Kubernetes Secrets. The frontend's only setting is the server-side `BACKEND_INTERNAL_URL`:
the browser never receives backend secrets, and no `NEXT_PUBLIC_*` variables are used.
AI providers and per-task models are covered in [docs/llm-configuration.md](docs/llm-configuration.md).

## Safety principles

Review-only workflow (no automatic application mode). Four explicit approval gates: job selection,
tailored resume, application review, final submission. No fabricated resume facts or answers.
Server-enforced minimum match score. No protected characteristics used in matching. Provider
credentials and CDP URLs never reach the browser; a Live View URL is handed only to the
signed-in owner of that browser session, at runtime, and is never stored in the database, job
events, logs or frontend bundles.

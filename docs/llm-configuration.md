# AI model configuration

ApplyWise works with any LLM provider. The operator picks the provider, model and API key, and can
use **a different model for each task**: a cheap, fast model for job-match scoring and a
stronger one for resume tailoring, for example. Everything is configured through environment
variables:

- **Local development:** `backend/.env` (or exported in your shell for `docker compose`).
- **Kubernetes:** non-secret settings go in the `backend-config` ConfigMap (your overlay's
  `config/backend-config.yaml`); API keys go in the `llm-api-credentials` Secret.

API keys never reach the browser. The frontend only learns which tasks are enabled and the model
name (`GET /api/v1/system/capabilities`).

The LLM handles language work (structuring a resume, drafting text) and can act as the
**decision model for job-match scoring**: it reads the full job description and rates how well
you fit it. Preference rules (location, salary, work mode, must-haves, excluded companies),
eligibility rules and the no-fabrication checks stay deterministic code. Everything an
LLM produces is shown to the user for review before it's used.

## Settings

| Variable | Meaning |
|---|---|
| `LLM_PROVIDER` | Default provider for model names without a prefix. `openai` (default), `anthropic`, `google_genai` (aliases: `google`, `gemini`, `claude`). |
| `LLM_MODEL` | Default model for **every** task. Unset means AI features are off (users enter resumes manually). |
| `LLM_MODEL_RESUME_EXTRACTION` | Override for turning an uploaded resume into structured data (milestone 2). |
| `LLM_MODEL_MATCH_SCORING` | Decision model for job-match scoring. After the rule-based pass, the best `MATCH_AI_SCORES_PER_RUN` matches of each run (default 25; `0` turns AI scoring off) are sent to it with the job's title, company, location and full description, your resume without name/contact details, and your role/skill goals. It returns a 0–100 fit score, shown as "Fit with job description (AI)" and weighted 0.40 in the overall score; must-have failures still cap the score and excluded companies still score 0. Without a model, scores are rule-based only. |
| `EMBEDDING_MODEL` | Optional embedding model for semantic job matching, `model` or `provider:model` (`openai`, `google_genai`; any OpenAI-compatible server via `LLM_BASE_URL`). Unset = built-in TF-IDF similarity, no API calls. When set, your profile text (resume plus preferences) and listing text are sent to that provider. Job vectors are cached per model. |
| `LLM_MODEL_RESUME_TAILORING` | Tailoring your resume to a selected job (milestone 4). Sent: the job's title, company and description, and your approved resume without name/contact details. The model returns a plan; employers, titles, dates and education are always copied from your resume, and invented claims are flagged for you before approval. |
| `LLM_MODEL_QUESTION_ANSWERING` | Override for drafting answers to application questions (milestone 6). |
| `LLM_MODEL_COVER_LETTER` | Writing a cover letter when an employer's form asks for one (browser automation). Sent: the job's title, company and description, and your tailored resume including your name and contact details (the letter is signed with your name). Numbers that appear in neither your resume nor the posting are flagged, and such a letter always waits for your review. Unset (and no `LLM_MODEL`) = you write the letter yourself when asked. |
| `LLM_MODEL_JOB_EXTRACTION` | Reading a job link you paste on the Jobs page, only when the page has no structured job data (Greenhouse, SmartRecruiters and pages with schema.org JobPosting data are read without AI). Sent: the page's text (no personal data). The model returns the title, company, location and description as shown on the page. Unset (and no `LLM_MODEL`) = such links fail and you enter the details yourself. |
| `LLM_BASE_URL` | Base URL of an OpenAI-compatible API (Ollama, vLLM, LM Studio, OpenRouter, LiteLLM, …). Applies to the `openai` provider. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY` | Provider-specific keys (Secret). |
| `LLM_API_KEY` | Fallback key used for any provider without a specific key (Secret). Not needed for keyless local servers. |
| `LLM_TEMPERATURE` | Default `0` (deterministic, factual output). |
| `LLM_TIMEOUT_S` | Per-request timeout, default `120`. Raise it for slow local models. |
| `LLM_MAX_RETRIES` | Provider retries, default `2`. |
| `LLM_MAX_INPUT_CHARS` | Longest resume text sent to the model, default `60000`. |

A model value is either `model` (uses `LLM_PROVIDER`) or `provider:model`. Only known provider
prefixes are treated as prefixes, so names containing colons, like Ollama's `llama3.1:8b`, work
as-is.

Empty values are treated as unset.

## Examples

### OpenAI

```dotenv
LLM_MODEL=gpt-4.1-mini
OPENAI_API_KEY=sk-...
```

### Anthropic

```dotenv
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-5-5
ANTHROPIC_API_KEY=sk-ant-...
```

### Google Gemini

```dotenv
LLM_PROVIDER=google_genai
LLM_MODEL=gemini-2.5-flash
GOOGLE_API_KEY=...
```

### Mixed: a different model per task

```dotenv
LLM_MODEL=openai:gpt-4.1-mini                           # default for everything else
LLM_MODEL_RESUME_EXTRACTION=anthropic:claude-sonnet-5-5
LLM_MODEL_RESUME_TAILORING=anthropic:claude-sonnet-5-5
LLM_MODEL_MATCH_SCORING=google_genai:gemini-2.5-flash
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
GOOGLE_API_KEY=...
```

### Ollama (local, no key)

```dotenv
LLM_MODEL=ministral-3:14b
LLM_BASE_URL=http://localhost:11434/v1            # docker compose: http://host.docker.internal:11434/v1
LLM_TIMEOUT_S=300
```

Use a model that supports tool calling / structured output. Resume extraction was verified with
`ministral-3:14b` (about 25 s per resume on a laptop).

Local embeddings for semantic matching work the same way:

```dotenv
EMBEDDING_MODEL=openai:nomic-embed-text   # ollama pull nomic-embed-text; uses LLM_BASE_URL
```

### OpenRouter (or any OpenAI-compatible gateway)

```dotenv
LLM_MODEL=meta-llama/llama-3.3-70b-instruct
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_API_KEY=sk-or-...
```

`LLM_BASE_URL` applies to every `openai:` model. To combine a gateway with another provider, give
the other tasks an explicit `anthropic:` or `google_genai:` prefix.

## Kubernetes

1. Put the model choice in your overlay's `config/backend-config.yaml`:

   ```yaml
   data:
     LLM_PROVIDER: openai
     LLM_MODEL: gpt-4.1-mini
     LLM_MODEL_RESUME_TAILORING: anthropic:claude-sonnet-5-5
   ```

2. Put the keys in the Secret (any subset):

   ```bash
   export OPENAI_API_KEY=sk-... ANTHROPIC_API_KEY=sk-ant-...
   ./scripts/create-secrets.sh            # also needs the other required variables
   # or update just this Secret:
   kubectl create secret generic llm-api-credentials -n job-platform \
     --from-literal=OPENAI_API_KEY="$OPENAI_API_KEY" \
     --from-literal=ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" \
     --dry-run=client -o yaml | kubectl apply -f -
   ```

3. Apply the overlay. Then restart so pods pick up the change, since environment variables are read
   at start:

   ```bash
   kubectl apply -k deploy/overlays/production
   kubectl rollout restart deployment/backend deployment/worker -n job-platform
   ```

The backend and worker both need the keys (the API reports capabilities; the worker makes the
calls). For an in-cluster model server, point `LLM_BASE_URL` at its Service, e.g.
`http://ollama.ollama.svc:11434/v1`.

## Checking the configuration

`GET /api/v1/system/capabilities` (signed in) shows each task's model and whether it's enabled. If
a task is disabled, it gives the reason (for example "No API key configured for provider
'anthropic'"). The profile page shows which model will extract your resume.

## Privacy and observability

- Resume text is sent to the configured provider. Choose a provider whose data-retention terms
  suit you, or run a local model.
- Each call is recorded in `llm_runs`: task, prompt version, provider, model, status, latency,
  token counts and error type. Prompts and outputs are **not** stored there, and keys are never
  logged.
- Prompts treat resume and job text as untrusted data, so instructions embedded in them are
  ignored. Extracted content is checked deterministically against the source, and anything not
  found is flagged for the user.

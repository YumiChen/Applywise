# Secrets

No secret values are committed to this repository. Create them with
[`scripts/create-secrets.sh`](../../scripts/create-secrets.sh) or the equivalent commands below,
or sync them from an external secret manager (External Secrets Operator, Sealed Secrets, Vault).

| Secret | Keys | Used by |
|---|---|---|
| `database-credentials` | `POSTGRES_USER`, `POSTGRES_PASSWORD` | postgres, backend, worker, scheduler, migrate |
| `application-security-credentials` | `APP_SECRET` (≥32 chars; HMAC key for tokens), `DATA_ENCRYPTION_KEYS` (Fernet key(s), comma-separated, newest first; encrypts application answers) | backend, worker, scheduler, migrate |
| `email-provider-credentials` | `SMTP_USERNAME`, `SMTP_PASSWORD` | backend, worker |
| `dataset-credentials` | `HF_TOKEN` (optional Hugging Face read token; the job dataset is public) | worker |
| `llm-api-credentials` | any of `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `LLM_API_KEY` (fallback) — all optional | backend, worker |
| `object-storage-credentials` | `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` — optional, only for `STORAGE_BACKEND=s3` with static keys | backend |
| `browser-use-credentials` | `BROWSER_USE_API_KEY` | backend, worker (optional: unset disables form filling) |

The frontend receives **none** of these.

`secrets.example.yaml` shows the shape with placeholders only. Do not fill it in and commit it.

## Encryption keys

`DATA_ENCRYPTION_KEYS` protects stored application answers (work authorization, self-identification…).
Generate one with:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Store a copy in your password manager / secret manager. **If every key is lost, encrypted answers
cannot be recovered** (users would have to re-enter them). To rotate, prepend a new key
(`new,old`), roll out, and keep the old key until it's no longer needed.

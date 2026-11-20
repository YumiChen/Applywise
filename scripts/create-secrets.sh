#!/usr/bin/env bash
# Create/update the Kubernetes Secrets ApplyWise needs, from environment variables.
# Values come from the operator's shell (or a secret manager) — never from files in Git.
#
#   export POSTGRES_USER=applywise POSTGRES_PASSWORD=... APP_SECRET=...
#   export DATA_ENCRYPTION_KEYS=...                      # Fernet key(s); see below
#   export SMTP_USERNAME=... SMTP_PASSWORD=...           # optional in development
#   export OPENAI_API_KEY=... ANTHROPIC_API_KEY=... GOOGLE_API_KEY=... LLM_API_KEY=...
#   export HF_TOKEN=...   # optional, Hugging Face read token
#                                                        # any you use (docs/llm-configuration.md)
#   export S3_ACCESS_KEY_ID=... S3_SECRET_ACCESS_KEY=... # only for STORAGE_BACKEND=s3 with static keys
#   export BROWSER_USE_API_KEY=...                       # needed from milestone 5
#   ./scripts/create-secrets.sh
#
# Generate an encryption key with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Rotate by prepending a new key (comma-separated); keep old keys until data is re-encrypted.
# LOSING ALL KEYS MAKES STORED APPLICATION ANSWERS UNREADABLE — back them up separately.
#
# Idempotent: re-running updates existing Secrets in place.
set -euo pipefail

NS="${NAMESPACE:-job-platform}"

require() {
  for v in "$@"; do
    if [[ -z "${!v:-}" ]]; then echo "error: $v is not set" >&2; exit 1; fi
  done
}

apply_secret() {
  local name="$1"; shift
  kubectl create secret generic "$name" --namespace "$NS" "$@" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "secret/$name configured"
}

require POSTGRES_USER POSTGRES_PASSWORD APP_SECRET DATA_ENCRYPTION_KEYS
if (( ${#APP_SECRET} < 32 )); then
  echo "error: APP_SECRET must be at least 32 characters" >&2; exit 1
fi

kubectl get namespace "$NS" >/dev/null 2>&1 || kubectl create namespace "$NS"

apply_secret database-credentials \
  --from-literal=POSTGRES_USER="$POSTGRES_USER" \
  --from-literal=POSTGRES_PASSWORD="$POSTGRES_PASSWORD"

apply_secret application-security-credentials \
  --from-literal=APP_SECRET="$APP_SECRET" \
  --from-literal=DATA_ENCRYPTION_KEYS="$DATA_ENCRYPTION_KEYS"

apply_secret email-provider-credentials \
  --from-literal=SMTP_USERNAME="${SMTP_USERNAME:-}" \
  --from-literal=SMTP_PASSWORD="${SMTP_PASSWORD:-}"

apply_secret llm-api-credentials \
  --from-literal=LLM_API_KEY="${LLM_API_KEY:-}" \
  --from-literal=OPENAI_API_KEY="${OPENAI_API_KEY:-}" \
  --from-literal=ANTHROPIC_API_KEY="${ANTHROPIC_API_KEY:-}" \
  --from-literal=GOOGLE_API_KEY="${GOOGLE_API_KEY:-}"

# Optional: only raises Hugging Face rate limits (the job dataset is public).
apply_secret dataset-credentials \
  --from-literal=HF_TOKEN="${HF_TOKEN:-}"

apply_secret object-storage-credentials \
  --from-literal=S3_ACCESS_KEY_ID="${S3_ACCESS_KEY_ID:-}" \
  --from-literal=S3_SECRET_ACCESS_KEY="${S3_SECRET_ACCESS_KEY:-}"

apply_secret browser-use-credentials \
  --from-literal=BROWSER_USE_API_KEY="${BROWSER_USE_API_KEY:-}"

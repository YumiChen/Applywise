# Deploying ApplyWise on Kubernetes

Kubernetes with Kustomize is the only supported deployment target. Everything runs in the
`job-platform` namespace. Docker Compose (`docker-compose.yml`) is for local development only.

```
deploy/
├── base/                       reusable resources
│   ├── config/                 backend-config + frontend-config ConfigMaps (shared with migrate/)
│   ├── migrate/                Alembic migration Job (applied explicitly, see below)
│   ├── namespace.yaml          job-platform, Pod Security "restricted" enforced
│   ├── serviceaccounts.yaml    token-less ServiceAccounts + least-privilege secrets Role
│   ├── network-policies.yaml   default-deny ingress + explicit allows
│   ├── postgres-statefulset.yaml / postgres-service.yaml
│   ├── redis-deployment.yaml / redis-service.yaml
│   ├── backend-* / worker-deployment.yaml / scheduler-deployment.yaml
│   └── frontend-*
├── overlays/
│   ├── development/            local images, console email, 2Gi PVC, no ingress
│   │   ├── config/             env ConfigMap patch (Kustomize Component)
│   │   └── migrate/            migration Job for this env
│   └── production/             pinned images, replicas, PDBs, example TLS Ingress, 20Gi PVC
│       ├── config/
│       └── migrate/
└── secrets/                    secret docs + placeholder-only example (not applied)
```

## 1. Cluster prerequisites

| Requirement | Notes |
|---|---|
| Kubernetes **1.28+** | Tested on kind (Kubernetes 1.3x). Any conformant distribution works: EKS, GKE, AKS, k3s, kind, minikube, Docker Desktop. |
| `kubectl` 1.28+ | Built-in Kustomize (`kubectl kustomize`, `kubectl apply -k`). |
| Default **StorageClass** with dynamic provisioning | Two `ReadWriteOnce` PVCs: PostgreSQL, 2Gi (dev) or 20Gi (prod); and `uploads` for resume files, 5Gi (dev) or 20Gi (prod). The uploads PVC isn't needed with S3 storage (§8). Set `storageClassName` in the overlay patches if there's no default. For production use a class with `reclaimPolicy: Retain` and snapshot support. |
| CNI that enforces **NetworkPolicy** | Calico, Cilium, or recent kindnet. Without it, policies are silently ignored (Services are still ClusterIP-only). |
| Ingress controller (production) | The example Ingress assumes **ingress-nginx** and **cert-manager**. Not needed for development. |
| Outbound internet from worker/backend | SMTP; your LLM provider's API (unless the model runs in-cluster); Hugging Face and Browser Use Cloud (`api.browser-use.com`, backend and worker). Browser sessions run in Browser Use Cloud, not in the cluster. |

### Resource footprint (requests / limits per pod)

| Workload | Replicas (dev / prod) | CPU req / lim | Memory req / lim |
|---|---|---|---|
| frontend | 1 / 2 | 50m / 500m | 128Mi / 384Mi |
| backend | 1 / 1 (more with S3, §8) | 100m / 1 | 256Mi / 512Mi |
| worker | 1 / 2 | 200m / 2 | 768Mi / 2Gi |
| scheduler | 1 / 1 | 25m / 250m | 128Mi / 256Mi |
| postgres | 1 / 1 | 100m / 1 | 256Mi / 1Gi |
| redis | 1 / 1 | 50m / 500m | 64Mi / 256Mi |

Development needs roughly **0.6 vCPU and 1.7 GiB** of requested capacity. Production roughly **1.0 vCPU and 2.75 GiB**.
The worker's memory is sized for job catalog imports, which stream ~25 MB parquet chunks (measured
peak about 700 MB per worker process).

## 2. Build and publish images

```bash
docker build -t <registry>/applywise-backend:<version>  backend
docker build -t <registry>/applywise-frontend:<version> frontend
docker push <registry>/applywise-backend:<version>
docker push <registry>/applywise-frontend:<version>
```

Images run as non-root UID 10001 with read-only root filesystems. No secrets are baked in at
build time: the frontend reads `BACKEND_INTERNAL_URL` at runtime.

For a local kind cluster: `kind load docker-image applywise-backend:dev applywise-frontend:dev`.

Set the image names and tags in **both** `overlays/<env>/kustomization.yaml` and
`overlays/<env>/migrate/kustomization.yaml`.

## 3. Validate the manifests

```bash
kubectl kustomize deploy/overlays/development
kubectl kustomize deploy/overlays/development/migrate
kubectl kustomize deploy/overlays/production
kubectl kustomize deploy/overlays/production/migrate
# Optional server-side validation against your cluster:
kubectl apply -k deploy/overlays/development --dry-run=server
```

## 4. Create the namespace and Secrets

```bash
kubectl apply -f deploy/base/namespace.yaml

export POSTGRES_USER=applywise
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export APP_SECRET="$(openssl rand -hex 32)"     # ≥ 32 chars
# Fernet key for encrypting application answers. KEEP A COPY: losing it loses those answers.
export DATA_ENCRYPTION_KEYS="$(python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())")"
export SMTP_USERNAME=... SMTP_PASSWORD=...       # optional in development (console email)
export OPENAI_API_KEY=...                        # or ANTHROPIC_API_KEY / GOOGLE_API_KEY / LLM_API_KEY
                                                 # (see docs/llm-configuration.md); optional
export BROWSER_USE_API_KEY=...                   # optional: AI form filling
./scripts/create-secrets.sh
```

Or create them by hand:

```bash
kubectl create secret generic database-credentials --namespace job-platform \
  --from-literal=POSTGRES_USER="$POSTGRES_USER" --from-literal=POSTGRES_PASSWORD="$POSTGRES_PASSWORD"
kubectl create secret generic application-security-credentials --namespace job-platform \
  --from-literal=APP_SECRET="$APP_SECRET" --from-literal=DATA_ENCRYPTION_KEYS="$DATA_ENCRYPTION_KEYS"
kubectl create secret generic email-provider-credentials --namespace job-platform \
  --from-literal=SMTP_USERNAME="$SMTP_USERNAME" --from-literal=SMTP_PASSWORD="$SMTP_PASSWORD"
kubectl create secret generic llm-api-credentials --namespace job-platform \
  --from-literal=OPENAI_API_KEY="$OPENAI_API_KEY"   # any provider keys you use
kubectl create secret generic browser-use-credentials --namespace job-platform \
  --from-literal=BROWSER_USE_API_KEY="$BROWSER_USE_API_KEY"
```

See [`deploy/secrets/README.md`](../deploy/secrets/README.md) for which workload uses which Secret.

**Hardening:**
- Enable [encryption at rest for Secrets](https://kubernetes.io/docs/tasks/administer-cluster/encrypt-data/)
  (on managed clusters, turn on KMS envelope encryption, e.g. EKS secrets encryption).
- For production, prefer an external secret manager (External Secrets Operator with AWS
  Secrets Manager, GCP Secret Manager, or Vault; or Sealed Secrets).
- Bind the `applywise-secrets-manager` Role only to the operators or CI that rotate secrets.
  Application pods have no Kubernetes API token at all.
- Never put credentials in ConfigMaps, `NEXT_PUBLIC_*` variables, or committed files.
  `.env` files are gitignored.

## 5. First install

```bash
# 1. Datastores + application (app pods wait in Init until the schema exists)
kubectl apply -k deploy/overlays/development
kubectl get pods -n job-platform

# 2. Database migrations
kubectl delete job backend-migrate -n job-platform --ignore-not-found
kubectl apply -k deploy/overlays/development/migrate
kubectl wait --for=condition=complete job/backend-migrate -n job-platform --timeout=300s
kubectl logs -n job-platform job/backend-migrate

# 3. Wait for rollout
kubectl rollout status deployment/backend   -n job-platform
kubectl rollout status deployment/worker    -n job-platform
kubectl rollout status deployment/scheduler -n job-platform
kubectl rollout status deployment/frontend  -n job-platform
```

Every backend, worker, and scheduler pod has a `wait-for-migrations` initContainer that blocks
until the database is at the Alembic head revision shipped in its image. Pods never run against
an older schema, whatever order the steps above happen in.

### Access (development, no domain needed)

```bash
kubectl port-forward -n job-platform svc/frontend 3000:3000
# open http://localhost:3000, request a link, then read it from the worker log:
kubectl logs -n job-platform deploy/worker | grep -A3 'EMAIL (console backend)'
```

### Verify

```bash
kubectl get pods -n job-platform                      # all Running/Completed, 0 restarts
kubectl get svc -n job-platform                       # all ClusterIP
kubectl exec -n job-platform deploy/backend -- \
  python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/readyz').read())"
```

## 6. Production: ingress and TLS

1. Install ingress-nginx and cert-manager, then create a `ClusterIssuer` named `letsencrypt-prod`
   (or change the annotation in `overlays/production/ingress.yaml`).
2. Set your host in `ingress.yaml` (both `tls.hosts` and `rules.host`), and set `PUBLIC_APP_URL`
   plus the SMTP settings in `overlays/production/config/backend-config.yaml`.
3. Point DNS at the ingress controller's load balancer.
4. Apply: `kubectl apply -k deploy/overlays/production`.

Only the frontend is exposed. TLS terminates at the ingress. HSTS is set by the ingress, and
session cookies are `Secure` (enforced: the backend refuses to start in production with
`COOKIE_SECURE=false`, a short `APP_SECRET`, or the console email backend).

`TRUSTED_PROXY_HOPS=1` assumes exactly one proxy (the ingress controller) appends to
`X-Forwarded-For` in front of the frontend. If you add a cloud load balancer that also appends
(e.g. an L7 ALB in front of nginx), raise it to `2`. Rate limiting depends on this value being
correct.

For a private instance, restrict who can sign in with `ALLOWED_EMAIL_DOMAINS` and/or
`ALLOWED_EMAILS` (comma-separated) in the backend ConfigMap. With both empty, anyone with an
email address can create an account.

## 7. Upgrades and rollback

```bash
# 1. Bump image tags in overlays/<env>/kustomization.yaml AND overlays/<env>/migrate/kustomization.yaml
kubectl kustomize deploy/overlays/production >/dev/null          # validate
# 2. Migrate first
kubectl delete job backend-migrate -n job-platform --ignore-not-found
kubectl apply -k deploy/overlays/production/migrate
kubectl wait --for=condition=complete job/backend-migrate -n job-platform --timeout=600s
# 3. Roll out (rolling update, maxUnavailable: 0 for backend and frontend)
kubectl apply -k deploy/overlays/production
kubectl rollout status deployment/backend -n job-platform
kubectl rollout status deployment/frontend -n job-platform
```

**Migration policy.** Migrations must stay backward-compatible with the previous release
(expand/contract). Add nullable columns and new tables first, and drop or rename only in a later
release. Then old pods keep working during the rolling update, and rollback stays safe.

**Rollback:**

```bash
kubectl rollout undo deployment/backend  -n job-platform
kubectl rollout undo deployment/frontend -n job-platform
kubectl rollout undo deployment/worker   -n job-platform
kubectl rollout status deployment/backend -n job-platform
```

Rolled-back pods wait in Init if their image expects an *older* head than the database has.
That's deliberate: it stops old code from running against an incompatible schema. Either
roll forward with a fix, or (only if the migration is reversible and you accept data loss in new
columns) downgrade the schema with
`kubectl run --rm -it alembic-downgrade -n job-platform --image=<new-backend-image> ... -- alembic downgrade -1`.
In both cases, revert the image tags in Git so the overlays match the cluster.

## 8. Backup and restore

Three things hold state: the **PostgreSQL database**, the **uploads volume** (original resume files;
PVC `uploads`, or your S3 bucket), and the **`DATA_ENCRYPTION_KEYS` secret**. Back up all three. A
database restore without the matching encryption keys leaves application answers unreadable.

### Uploaded files

With `STORAGE_BACKEND=local` the files live on the `uploads` PVC, mounted on the backend at
`/data/uploads`. Back it up with volume snapshots (CSI `VolumeSnapshot`) or by copying it out:

```bash
kubectl exec -n job-platform deploy/backend -- tar -C /data/uploads -czf - . > uploads-$TS.tgz
# restore: kubectl exec -i -n job-platform deploy/backend -- tar -C /data/uploads -xzf - < uploads-<ts>.tgz
```

With S3, enable bucket versioning and lifecycle rules instead.

### Scaling the backend: switch file storage to S3

The `uploads` PVC is `ReadWriteOnce`, so the backend runs as **one replica** and its rollouts
replace the pod in place (`maxSurge: 0`), which means a few seconds of downtime per deploy. To run
several backend replicas, store files in S3-compatible object storage (AWS S3, MinIO, Cloudflare
R2, GCS with interoperability):

```yaml
# overlay config/backend-config.yaml
data:
  STORAGE_BACKEND: s3
  S3_BUCKET: my-applywise-uploads
  S3_REGION: us-east-1
  # S3_ENDPOINT_URL: https://minio.example.com   # non-AWS only
```

Give the backend credentials through the `object-storage-credentials` Secret (`S3_ACCESS_KEY_ID`,
`S3_SECRET_ACCESS_KEY`), or through workload identity (EKS IRSA / Pod Identity, GKE Workload
Identity) with those keys left empty. Objects are written with server-side encryption. Then raise
the backend replicas, restore `maxSurge: 1, maxUnavailable: 0`, add a backend PodDisruptionBudget,
and remove the `uploads` volume and PVC. To migrate existing files, copy the volume's contents to
`s3://<bucket>/<S3_PREFIX>` with the same relative paths.

### PostgreSQL

#### Backup

```bash
TS=$(date -u +%Y%m%dT%H%M%SZ)
kubectl exec -n job-platform postgres-0 -- \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "applywise-$TS.dump"
```

Store dumps encrypted and off-cluster (e.g. `age`/`gpg`, then object storage with versioning).
Suggested retention: 7 daily, 4 weekly, 12 monthly. Automate this with a CronJob or your platform's
volume snapshots (an in-repo backup CronJob is planned for milestone 8). Dumps contain personal
data, so treat them as sensitive.

#### Restore test (do this regularly)

```bash
kubectl exec -n job-platform postgres-0 -- sh -c 'createdb -U "$POSTGRES_USER" restore_test'
kubectl exec -i -n job-platform postgres-0 -- \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d restore_test --no-owner' < applywise-<ts>.dump
kubectl exec -n job-platform postgres-0 -- \
  sh -c 'psql -U "$POSTGRES_USER" -d restore_test -c "select count(*) from users" -c "select * from alembic_version"'
kubectl exec -n job-platform postgres-0 -- sh -c 'dropdb -U "$POSTGRES_USER" restore_test'
```

#### Disaster recovery (replace the live database)

```bash
kubectl scale deployment/backend deployment/worker deployment/scheduler -n job-platform --replicas=0
kubectl exec -i -n job-platform postgres-0 -- \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < applywise-<ts>.dump
kubectl apply -k deploy/overlays/<env>          # restores replica counts
```

#### Verify persistence across pod restarts

```bash
kubectl exec -n job-platform postgres-0 -- sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select count(*) from users"'
kubectl delete pod postgres-0 -n job-platform
kubectl wait --for=condition=ready pod/postgres-0 -n job-platform --timeout=120s
kubectl exec -n job-platform postgres-0 -- sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select count(*) from users"'   # same count
kubectl get pvc -n job-platform                 # data-postgres-0 Bound
```

Deleting the StatefulSet keeps the PVC. Deleting the **PVC** (or the namespace) deletes the data
unless the StorageClass uses `Retain`.

## Job catalog (milestone 3)

Jobs come from the public Hugging Face dataset
[`feder-cr/jobs`](https://huggingface.co/datasets/feder-cr/jobs). The **worker** needs outbound
HTTPS to `huggingface.co` (and its CDN). Nothing is stored per user: one shared catalog is imported
and each user's matches reference it.

* **Schedule** (Celery Beat in the `scheduler` pod): catalog import hourly at :25 (new dataset
  builds only), due per-user discovery every 5 minutes, stale-listing sweep daily at 03:40.
* **Size**: only listings matching some user's preferences are kept, typically a few thousand
  rows per day of dataset. Tune with `INGEST_*` and `MATCH_*` in the ConfigMap.
* **Rate limits**: optional `HF_TOKEN` in the `dataset-credentials` Secret.
* **Licensing**: the dataset aggregates listings from several sources under mixed terms. Review
  the dataset card before running a public instance; ApplyWise links to the original listing and
  never presents a dataset row as an official application page.
* **Inspect runs**: `SELECT source, trigger, status, rows_scanned, rows_kept, inserted, updated,
  error, started_at FROM ingestion_runs ORDER BY started_at DESC LIMIT 10;`

## 9. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Pods stuck in `Init:0/1` | `kubectl logs <pod> -c wait-for-migrations`. "waiting for [rev]" means the migration Job hasn't run for this image. "database not reachable" means Postgres isn't ready or the credentials are wrong. |
| `CreateContainerConfigError` | A referenced Secret or key is missing. `kubectl describe pod <pod>`, then re-run `scripts/create-secrets.sh`. |
| Migration Job never completes | `kubectl logs job/backend-migrate -c wait-for-postgres` and `-c migrate`. Jobs are immutable: delete the Job before re-applying. |
| Backend exits with a `Settings` validation error | Production guardrails: `APP_SECRET` ≥ 32 chars, `EMAIL_BACKEND=smtp`, `COOKIE_SECURE=true`. |
| Sign-in link email never arrives | `kubectl logs deploy/worker` for SMTP errors. Check the SMTP settings in the ConfigMap and `email-provider-credentials`. In dev the link is printed to the worker log. |
| "Cross-origin request rejected" (403) | `PUBLIC_APP_URL` doesn't match the URL in the browser (scheme, host, and port must match). |
| Logged out immediately / cookie not set | Serving over plain HTTP with `COOKIE_SECURE=true`. Use TLS, or the development overlay for port-forwarding. |
| Everyone shares one rate limit | `TRUSTED_PROXY_HOPS` is wrong for your proxy chain (see §6). |
| PVC `Pending` | No default StorageClass. Set `storageClassName` in `patches/postgres-storage.yaml`. |
| NetworkPolicies have no effect | Your CNI doesn't enforce them. Install Calico or Cilium. |
| Pod rejected with a PodSecurity violation | The namespace enforces the `restricted` profile. Keep the provided `securityContext` blocks intact. |

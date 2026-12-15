# ClinGPT Runbook

Operations guide for the ClinGPT service on server2. It is written for the person who deploys, monitors and fixes the service. For the API itself see `docs/API.md`.

**Scope.** This runbook covers only the ClinGPT project in `/home/deploy/ClinGPT`. The same server also holds other, separate projects (for example `clingpt-text`). Do not edit, restart or inspect them while following this document.

## Contents

- [Architecture](#architecture)
- [Deploy and rollback](#deploy-and-rollback)
- [Environment variables](#environment-variables)
- [Secrets and rotation](#secrets-and-rotation)
- [Health and logs](#health-and-logs)
- [Troubleshooting](#troubleshooting)
- [The alert suggestion model](#the-alert-suggestion-model)
- [Rebuilding the server from scratch](#rebuilding-the-server-from-scratch)
- [Candidates for later cleanup](#candidates-for-later-cleanup)

## Quick reference

Run server commands in `/home/deploy/ClinGPT`.

| I want to... | Do this |
|---|---|
| Check the service is up | `curl -fsS http://localhost:8001/health/` |
| See the containers | `docker ps --filter name=inteam-ai-` |
| Read the latest logs | `docker logs --timestamps --tail 100 inteam-ai-django 2>&1` |
| Find failed pushes | `docker logs --since 24h --timestamps inteam-ai-django 2>&1 \| grep -E "Notification failed\|firebase_init_failed\|FCM token is stale\|Failed to send\|skipping send"` |
| Undo a bad deploy | GitHub, **Actions**, **Emergency Rollback**, enter the last good SHA (see "Rollback") |
| Change a setting | "Changing a value safely" in "Environment variables" |
| Rotate the webhook secret | "Rotating the webhook secret" in "Secrets and rotation" |
| Understand an error | "Troubleshooting" |

Never do these on this server:

- `docker system prune`, `docker image prune` or similar. They also remove images and data that other projects on the server use.
- Edit, restart or inspect any other project in `/home/deploy` (for example `clingpt-text`).
- Run `docker compose config` without `-q`, or `docker inspect` on the Django container, and paste the output anywhere: both print secrets.
- Put a secret on a command line, in git, in a chat or in a ticket.

## Architecture

ClinGPT runs with Docker Compose from `/home/deploy/ClinGPT`, using `docker-compose.production.yml`. Compose names the project `clingpt` after the folder.

| Container | Image | Port (server only) | Role |
|---|---|---|---|
| `inteam-ai-django` | `inteam-ai-service:latest` (built by CI) | `127.0.0.1:8001` | The API. Gunicorn with 3 workers of 2 threads and a 120 second timeout. On start it runs `migrate` and `collectstatic`, then gunicorn. Its health check calls `/health/` every 30 seconds. |
| `inteam-ai-postgres` | `pgvector/pgvector:pg16` | `127.0.0.1:5433` (container port 5432) | The database. Volume `clingpt_postgres_data`. Holds the tables read by `analyze-patient` (`patients`, `vital_readings`). |
| `inteam-ai-redis` | `redis:7-alpine` | `127.0.0.1:6379` | Redis. Django starts only after it is healthy, but the production settings do not use it for the cache (no `CACHE_BACKEND` is set), so the cache is in each worker's memory. |

- All three containers share the network `clingpt_django_ai_network`. Every port is bound to `127.0.0.1`; the service is reachable from outside only through whatever web server or proxy is configured in front of it (not part of this repository).
- Django starts only when Postgres and Redis report healthy.
- Callers: the Rex API calls `sensor-webhook` and the Laravel EMR calls `analyze-patient`, both with the `X-Webhook-Secret` header. ClinGPT does not call Rex or Laravel.
- Outbound calls: OpenAI (the alert suggestion and the patient report) and Firebase Cloud Messaging (the push).
- The image is built by CI, pushed to GitHub Container Registry, pulled on the server and tagged there as `inteam-ai-service:latest`.

**What exists only on the server (never in git):**

| Item | Details |
|---|---|
| `/home/deploy/ClinGPT/.env.production` | All settings and secrets. Mode `600`. Read by compose, which passes the values to the containers. |
| `/home/deploy/ClinGPT/firebase-service-account.json` | Firebase credentials. Mounted read-only into the Django container at `/app/firebase-service-account.json`. The container runs as `appuser` (uid 1000), so the file must stay readable by uid 1000. |
| `logs/`, `media/`, `staticfiles/` | Folders mounted into the Django container. |

**What CI copies to the server on every deploy:** `docker-compose.production.yml` and `scripts/init_pgvector.sql`. Do not edit these two files on the server; the next deploy overwrites them. Change them in the repository.

`scripts/init_readonly_user.sql` is no longer mounted by the compose file. Ignore any old copy of it.
## Deploy and rollback

### How a deploy works

A push to `master` starts the workflow `CI/CD Pipeline` (`.github/workflows/deploy.yml`). A pull request runs only the first job.

| Job | What it does |
|---|---|
| `test` | Installs the dependencies, runs flake8 (informational: it does not fail the job), runs the four unit-test modules (`test_notifications`, `test_sensor_readings`, `test_endpoint_auth`, `test_alert_advice`) with dummy vitals and Laravel databases, runs `migrate` and `populate_guidelines` on a throw-away SQLite file, starts a test server and runs the integration script `test_clin_gpt.py`. |
| `build-and-push` | Builds the Docker image and pushes it to GitHub Container Registry with three tags: `latest`, the full commit SHA and the 7-character short SHA. Runs only after `test` passes. |
| `deploy` | Runs in the GitHub environment `production`, after `build-and-push`. Copies `docker-compose.production.yml` and `scripts/init_pgvector.sql` to the server, then runs the steps below over SSH. |

The `deploy` job runs these steps on the server, in `PROJECT_PATH`:

1. Pull the image for the exact commit SHA and tag it as `<registry image>:latest` and as `inteam-ai-service:latest` (the name the compose file runs).
2. Stop with an error if `.env.production` is missing.
3. Run `docker compose -f docker-compose.production.yml config -q`. This only validates the compose file (syntax and variable substitution). If it fails, the job stops **before** anything is stopped, so a broken compose file cannot take the service down.
4. Run `docker compose down` (removes the containers; volumes and data are kept), then `docker compose up -d` (starts all three containers).
5. Call `http://localhost:8001/health/` every 5 seconds, up to 12 times (60 seconds). If it never answers, the job prints the last 200 log lines of `inteam-ai-django` and fails.

CI needs these GitHub repository secrets (names only): `SERVER_HOST`, `SERVER_USERNAME`, `SERVER_SSH_KEY`, `PROJECT_PATH` (the ClinGPT folder, `/home/deploy/ClinGPT`), `OPENAI_API_KEY` (used by the CI test steps), and the optional `SERVER_PORT` and `GHCR_PAT`.

### What to expect during a deploy

- **Every deploy restarts all three containers, even a docs-only push.** The API is unavailable for a short time while the containers stop, start and run `migrate`. A reading sent during that window is lost, because the service does not queue or retry. Prefer quiet hours.
- Do not push twice in quick succession. A newer deploy cancels one that is still running, which can leave the containers stopped.
- If the health check fails, the old containers are already gone, so the service is **down**. Roll back at once (below) or fix and push.
- A deploy cannot fix a missing or wrong value in `.env.production`. If the new version needs a new variable, add it on the server first (see "Environment variables").

### Watching a deploy and checking it

On GitHub open the repository, then **Actions**, then the newest `CI/CD Pipeline` run. All three jobs must be green; the `deploy` log ends with `Deployment completed successfully!`.

Then check on the server:

```bash
cd /home/deploy/ClinGPT
docker ps --filter name=inteam-ai-
curl -fsS http://localhost:8001/health/
```

Expected: three containers with `(healthy)` and a JSON answer with `"status": "healthy"`.

### Rollback

Use the rollback when a deploy broke the service or the callers and a fix is not quick and obvious. Roll back first, fix afterwards. Prefer fixing forward only when the service still works and the fix is one small change.

1. Find the commit SHA of the last good version. On GitHub, **Actions**, **CI/CD Pipeline**: take the commit of the last run whose `deploy` job was green before the bad one. The 7-character short SHA from `git log --oneline` is enough. Only commits that CI built from `master` have an image.
2. On GitHub, **Actions**, **Emergency Rollback**, **Run workflow**, paste the SHA into `tag` and run it.
3. The workflow pulls that image, tags it as `inteam-ai-service:latest`, validates the compose file, runs `docker compose down`, starts `django` (Postgres and Redis start as its dependencies) and waits up to 60 seconds for `/health/`. It ends by listing the containers.
4. Check as in "Watching a deploy and checking it".

What a rollback does **not** undo:

- **The database.** The Django container runs `migrate` on every start, so migrations from the bad version stay applied. A change that removed or renamed a column can break the older image. Look at the migrations in the bad commit before rolling back.
- **`.env.production` and the compose file on the server.** A deploy copies the newest compose file and a rollback keeps it. If the bad change was in the compose file, revert it in git and push instead.
- **The next push.** Any push to `master` deploys `master` again, including the bad change. After a rollback, revert or fix `master` before anyone pushes.

A rollback restarts all containers, so it causes the same short outage as a deploy.

### Manual rollback on the server

Use this only if GitHub Actions is unavailable. Replace `<image-repo>` with the lowercase registry path of the image (`ghcr.io/<owner>/<repo>`, all lowercase) and `<SHA>` with the commit SHA.

```bash
cd /home/deploy/ClinGPT
docker pull <image-repo>:<SHA>
docker tag <image-repo>:<SHA> inteam-ai-service:latest
docker compose -f docker-compose.production.yml config -q
docker compose -f docker-compose.production.yml up -d django
curl -fsS http://localhost:8001/health/
```

If the image is private, log in to the registry first. Do not run `docker system prune`, `docker image prune` or similar: they also remove images that other projects on this server use.
## Environment variables

All settings live in `/home/deploy/ClinGPT/.env.production` on the server. The file is never committed; `.env.example` in the repository lists every variable with placeholders. Compose reads the file and passes the values to the containers.

### Required on the server

The service is wrong or unusable without these.

| Variable | Why it is required |
|---|---|
| `SECRET_KEY` | Django secret key. The code default is insecure. |
| `DEBUG` | Must be `False` on the server (the code default is `False`). |
| `ALLOWED_HOSTS` | Comma-separated host names the service answers to. |
| `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | The Postgres connection. If `DB_ENGINE` is missing the code falls back to a SQLite file inside the container, and the data is lost on every deploy. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Used by the Postgres container to create the database on first start. Keep them equal to `DB_NAME`, `DB_USER` and `DB_PASSWORD`. |
| `OPENAI_API_KEY` | Used for the alert suggestion and the patient report. |
| `WEBHOOK_SHARED_SECRET` | The shared secret for both endpoints. If it is empty or missing, every request gets 401. |

The Firebase credentials are a file, not a variable: `firebase-service-account.json` in the ClinGPT folder. Compose sets `FIREBASE_CREDENTIALS_PATH=/app/firebase-service-account.json` itself.

### Optional (the code has a default)

`OPENAI_MODEL`, `OPENAI_TIMEOUT`, `GUARDRAILS_ENABLED`, `GUARDRAILS_LOG_PHI_DETECTIONS`, `SPACY_MODEL`, `RAG_ENABLED`, `RAG_EMBEDDING_MODEL`, `RAG_EMBEDDING_DIMENSION`, `RAG_TOP_K_RESULTS`, `RAG_SIMILARITY_THRESHOLD`, `CORS_ADDITIONAL_ORIGINS`, `CORS_ALLOW_ALL`, `CACHE_BACKEND`, `CACHE_LOCATION`, `DB_CONN_MAX_AGE`.

**Never set `ALERT_ADVICE_MODEL` in `.env.production`.** The model for the alert suggestion is pinned in `config/settings.py` (see "The alert suggestion model").

### Present on the server but not used by the current code

These names exist in `.env.production` but nothing in the running service reads them, so they have no effect: `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `REDIS_URL`, `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `VITALS_DB_ENGINE`, `VITALS_DB_HOST`, `VITALS_DB_NAME`, `VITALS_DB_PORT`, `VITALS_DB_USER`, `LARAVEL_DB_ENGINE`, `LARAVEL_DB_HOST`, `LARAVEL_DB_DATABASE`, `LARAVEL_DB_USERNAME`, `LARAVEL_DB_PASSWORD`, `LARAVEL_DB_PORT`. They are candidates for later cleanup. Leave them until the code that defines them is removed.

List the variable **names** on the server without showing any value:

```bash
cd /home/deploy/ClinGPT
grep -E '^[A-Za-z_][A-Za-z0-9_]*=' .env.production | cut -d= -f1 | sort
```

Check that every required name exists:

```bash
cd /home/deploy/ClinGPT
for v in SECRET_KEY DEBUG ALLOWED_HOSTS DB_ENGINE DB_NAME DB_USER DB_PASSWORD DB_HOST DB_PORT POSTGRES_DB POSTGRES_USER POSTGRES_PASSWORD OPENAI_API_KEY WEBHOOK_SHARED_SECRET; do
  grep -q "^$v=" .env.production && echo "ok       $v" || echo "MISSING  $v"
done
```

### Changing a value safely

Do this when you add or change a variable. Never type a secret on the command line (it ends up in the shell history) and never paste one into a chat or ticket.

1. Back up the file with restricted permissions:

```bash
cd /home/deploy/ClinGPT
cp -p .env.production .env.production.bak.$(date +%Y%m%d-%H%M%S)
chmod 600 .env.production.bak.*
```

2. Edit the file in an editor (`nano .env.production`). Use `NAME=value` with no spaces around `=`. If a value contains `$`, wrap the value in single quotes, because compose treats `$` in an env file as a variable reference.
3. Check the mode is still `600`, and that compose accepts the file:

```bash
ls -l .env.production
docker compose -f docker-compose.production.yml config -q && echo compose-ok
```

4. Recreate the Django container. A plain `docker restart` does **not** reload the file, because compose reads it only when it creates the container:

```bash
docker compose -f docker-compose.production.yml up -d --force-recreate django
```

5. Check health and logs:

```bash
docker ps --filter name=inteam-ai-
curl -fsS http://localhost:8001/health/
docker logs --tail 50 inteam-ai-django
```

6. If it fails, restore the backup (`cp -p .env.production.bak.<stamp> .env.production`) and repeat step 4.
7. When the service is healthy, delete the backup: it contains the old secrets (`rm .env.production.bak.<stamp>`).

Two cautions:

- Changing `POSTGRES_USER` or `POSTGRES_PASSWORD` does **not** change an existing database. Postgres reads those values only when it first creates the database. To change the database password, change it inside Postgres and then update `DB_PASSWORD` and `POSTGRES_PASSWORD` to match.
- Do not paste the output of `docker inspect` or `docker compose config` into a chat. They print the environment, including secrets.
## Secrets and rotation

### Where each secret lives

| Secret | Where it is stored | Who holds a copy |
|---|---|---|
| `WEBHOOK_SHARED_SECRET` | `.env.production` on the server | The Rex team (calls `sensor-webhook`) and the teams that call `analyze-patient`. Keep a list of the people on those teams who know it. |
| `OPENAI_API_KEY` | `.env.production` on the server **and** the GitHub Actions secret `OPENAI_API_KEY` (used by the CI test steps) | The operator and whoever manages the OpenAI account and the GitHub repository settings. |
| Firebase service-account key | `firebase-service-account.json` on the server; the key is created in the Firebase / Google Cloud console | The operator and whoever manages the Firebase project. |
| `SECRET_KEY` (Django) | `.env.production` on the server | The operator. The API does not use sessions or signed cookies, so changing it has no effect on callers. |
| Database password (`DB_PASSWORD`, `POSTGRES_PASSWORD`) | `.env.production`, and inside Postgres | The operator. |
| Deploy credentials (`SERVER_SSH_KEY`, `GHCR_PAT`, `SERVER_HOST`, `SERVER_USERNAME`, `PROJECT_PATH`) | GitHub repository secrets | People with admin access to the repository. |

Rules for all of them: never put a secret in git, a chat, a ticket, a log or a screenshot, and never type one on a command line (it is saved in the shell history). Show a value on screen only to copy it straight into a password manager.

**Old test token in git history.** The commits `a9cec47` and `9af3e6f` contain an old hard-coded test FCM token (`TEST_FCM_TOKEN_OVERRIDE`), which is no longer in any current file. History was deliberately not rewritten, because a force-push to master would trigger a deploy and break every clone. A device registration token is useless without the Firebase credentials. Whether that test phone has refreshed or retired the token is not recorded. Add the date here when it is known.

### Rotating the webhook secret

The service accepts exactly **one** secret value. From the moment the server restarts with the new value until a caller switches to it, that caller's requests get 401 and are lost. So rotate at a quiet time, agreed with the callers, and have them ready to switch within minutes.

1. **Agree a time with the Rex team and the other callers.** Each team names a person who will change its configuration at that time, and a way to reach them.
2. **Generate the new value on the server, and keep it out of chat.** The value is shown once on your screen:

```bash
openssl rand -hex 32
```

   Put it into the shared password manager entry that the callers can read. Each team prepares its change (new header value ready to deploy) but does **not** deploy yet.
3. **At the agreed time, change the server.** Back up the file and edit it as described in "Changing a value safely" (steps 1 to 4 of that section): paste the new value after `WEBHOOK_SHARED_SECRET=` in the editor, then recreate the Django container. From this moment the old value returns 401.
4. **The callers switch** to the new value, now.
5. **Verify** from your laptop (PowerShell). Read each value with a hidden prompt so it is not saved in the history:

```powershell
function Read-Secret { $s = Read-Host "Secret" -AsSecureString; [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)) }
$url = 'https://<HOST>/api/v1/clin-gpt/sensor-webhook/'
$body = '{"device_id":"rotation-check"}'

# OLD value: expect 401
$old = Read-Secret
$body | curl.exe -sS -o NUL -w "%{http_code}`n" -X POST $url -H "Content-Type: application/json" -H "X-Webhook-Secret: $old" --data-binary "@-"

# NEW value: expect 400 (the secret is accepted; "No vitals provided" because the body has no vitals, so no push is sent)
$new = Read-Secret
$body | curl.exe -sS -o NUL -w "%{http_code}`n" -X POST $url -H "Content-Type: application/json" -H "X-Webhook-Secret: $new" --data-binary "@-"
```

6. **Ask each caller to confirm** that its real traffic works (a normal reading returns 200 and a critical reading returns `notification_status` `sent`).
7. **Delete the old value from every place that held it:** the backup `.env.production.bak.<stamp>` on the server, the old password manager entry, the callers' old configuration, and any notes, scripts or tickets. Only then is the rotation finished.

If something goes wrong in step 3, restore the backup file and recreate the Django container; the old value works again.

### Rotating the Firebase credentials

1. In the Firebase / Google Cloud console, open the project's **Service accounts**, create a new private key and download the JSON file.
2. Copy it to the server next to the old one (from your laptop):

```powershell
scp .\<downloaded-key>.json <user>@<server>:/home/deploy/ClinGPT/firebase-service-account.json.new
```

3. On the server, keep the old file, put the new one in place with restricted permissions, and recreate the container. Recreating is required: the file is mounted into the container as a single file, and replacing it leaves the running container looking at the old one.

```bash
cd /home/deploy/ClinGPT
cp -p firebase-service-account.json firebase-service-account.json.old
chmod 600 firebase-service-account.json.new
mv firebase-service-account.json.new firebase-service-account.json
docker compose -f docker-compose.production.yml up -d --force-recreate django
```

4. Verify: the container can read the file, and a critical reading for the **test phone** returns `notification_status` `sent` and shows on the phone:

```bash
docker exec inteam-ai-django test -r /app/firebase-service-account.json && echo readable
docker logs --tail 100 inteam-ai-django | grep -c firebase_init_failed
```

   Expected: `readable`, and a count of `0`.
5. Delete the old key **in the Google Cloud console** (this is what makes it unusable), then delete `firebase-service-account.json.old` on the server and the downloaded file on your laptop.

### Rotating the OpenAI key

1. Create a new key in the OpenAI dashboard.
2. Replace `OPENAI_API_KEY` in `.env.production` and recreate the Django container ("Changing a value safely").
3. Replace the GitHub Actions secret `OPENAI_API_KEY` (repository **Settings**, **Secrets and variables**, **Actions**). If you forget this, only the CI steps that use it fail.
4. Verify with `analyze-patient` for a patient id that exists in the database (ask the Rex team for a test patient id). Expect HTTP 200 with `"success": true`. HTTP 502 means the OpenAI call failed. You can also check the logs:

```bash
docker logs --tail 100 inteam-ai-django | grep "OpenAI API Error"
```

   Expected: no output. The alert suggestion falls back to a fixed sentence when the key is wrong, so a webhook response alone does not prove the new key works.
5. Revoke the old key in the OpenAI dashboard.

### Rotation schedule

- Rotate the webhook secret **every 6 months**, and at once if it may have been exposed (pasted in a chat, ticket, log or screenshot) or if someone who knew it leaves.
- Calendar reminder text: `Rotate the ClinGPT webhook secret - see docs/RUNBOOK.md, Secrets and rotation`.
- Last rotation: not recorded. Write the date here after each rotation.
- Handover decision (15 December 2026): the webhook secret was not rotated during the handover. The next rotation is due by 15 June 2027, or earlier if the secret may have been exposed.

## Health and logs

### Health

Run these on the server in `/home/deploy/ClinGPT`:

```bash
cd /home/deploy/ClinGPT
docker ps --filter name=inteam-ai-
docker inspect --format '{{.State.Health.Status}} restarts={{.RestartCount}}' inteam-ai-django
curl -fsS http://localhost:8001/health/
docker stats --no-stream inteam-ai-django inteam-ai-postgres inteam-ai-redis
df -h .
```

Healthy looks like this: all three containers `Up ... (healthy)`, `healthy restarts=0` (a growing restart count means the container keeps crashing), and a JSON answer with `"status": "healthy"`. The public address does not forward `/health/` to ClinGPT (on 15 December 2026 it returned the EMR's 404 page), so check it on the server. From outside, `analyze-patient` without the secret should return HTTP 401, which shows that the public address reaches ClinGPT.

### What the logs contain

The Django container writes to its standard output and error, which Docker keeps. Read it with `docker logs`.

- **Gunicorn access log:** one line per request with the client address, method, path and HTTP status. The `X-Webhook-Secret` header and the request body are **not** in it. The `analyze-patient` path contains the patient id.
- **Application messages: only warnings and errors.** The project does not configure logging, so informational messages (for example the severity of a reading, which suggestion source was used, or the successful push result) are **not** printed.
- No secret is written to the logs. A device id appears in some lines. When a token is stale, the first 20 characters of the FCM token are printed (see below), and nothing else of any token.

Application messages you can see:

| Message | Meaning |
|---|---|
| `[Webhook] Notification failed for device_id=<id>: <error>` | A push was not sent although there was an alert. `<error>` is the reason (for example `NotRegistered`). |
| `FCM token is stale (NotRegistered): <first 20 characters>...` | The phone's token is no longer valid. The app must send a new one. |
| `firebase_init_failed: <reason>` | The server could not start Firebase. The reason is the operating-system error or the exception name, never file contents (for example `No such file or directory`, `PermissionError`). |
| `Failed to send push notification to token: <error>` | Firebase refused the message. |
| `[Webhook] Failed to send notification: <error>` | Unexpected error while sending. |
| `send_alert_to_token called with no token - skipping send` | An alert happened but the request had no `fcm_token` (`notification_status` `skipped`). |
| `[Webhook] device_id=<id> ignored out-of-range fields: {...}` | A request had vitals outside the valid range. |
| `Alert advice rejected (<reason>), using fallback` | The model's suggestion was unusable (`more_than_one_line`, `not_english`, `too_long`, ...), so the fixed sentence was sent. |
| `Alert advice generation failed, using fallback: <error>` | The model call failed, so the fixed sentence was sent. Many of these mean a problem with the OpenAI key or account. |
| `OpenAI API Error (vitals report): <error>`, `OpenAI API timeout: ...`, `[analyze-patient] ...` | Problems in `analyze-patient`. |
| `Unexpected error in analyze-patient: ...` followed by a traceback | A server error in `analyze-patient`. |

### Reading the logs

The messages go to standard error, so always add `2>&1` before piping.

```bash
cd /home/deploy/ClinGPT
# The last 100 lines, with times
docker logs --timestamps --tail 100 inteam-ai-django 2>&1

# Everything since a time window
docker logs --timestamps --since 1h inteam-ai-django 2>&1

# Webhook requests with their HTTP status (the status is the 9th field)
docker logs --since 24h inteam-ai-django 2>&1 | grep "sensor-webhook" | awk '{print $9}' | sort | uniq -c

# Follow live (stop with Ctrl+C)
docker logs --follow --tail 20 inteam-ai-django 2>&1
```

A healthy webhook shows mostly `200`. Many `401` means a caller has the wrong secret. Many `400` means callers send bad or empty readings.

If the container is restarting, also read the last lines of the previous run: `docker logs --tail 200 inteam-ai-django 2>&1`.

### Find failed pushes

One query shows every failed push, stale token, Firebase problem and skipped push in the last 24 hours:

```bash
cd /home/deploy/ClinGPT
docker logs --since 24h --timestamps inteam-ai-django 2>&1 | grep -E "Notification failed|firebase_init_failed|FCM token is stale|Failed to send|skipping send"
```

No output means no failed push was logged in that period. Remember that a push that was `sent` is not logged (information messages are off), so this query can only show failures.
## Troubleshooting

### Symptoms and fixes

| Symptom | Likely cause | What to do |
|---|---|---|
| A caller gets **401** | The header is missing, misspelled (it must be exactly `X-Webhook-Secret`) or has the wrong value (extra spaces or quotes in the caller's configuration, or a rotation the caller has not applied). Or the server has no secret: `WEBHOOK_SHARED_SECRET` is missing or empty in `.env.production`, or the container was not recreated after the file was edited. A proxy in front must also pass the header through. | Ask the caller to compare its value with the current one. On the server run the secret check below. Check the access log for the status codes. After any edit of `.env.production` recreate the Django container. |
| `notification_status` is `failed` and `notification_error` is `NotRegistered` | The phone's FCM token is no longer valid (app reinstalled, token refreshed, app data cleared). The alert was **not** delivered. | The mobile app must get a new FCM token and send it with the next request. If it keeps happening for a token that was just refreshed, check that the token comes from the same Firebase project as the service-account file. |
| `notification_status` is `skipped` | The request had an alert but no `fcm_token`. | The caller must send `fcm_token` in every request. |
| `notification_error` starts with `firebase_init_failed` | The server cannot start Firebase. The text after the colon says why: `No such file or directory` (the file is missing), `IsADirectoryError` (the file was missing when the container was created, so Docker made a folder of that name), `PermissionError` (uid 1000 cannot read the file), `ValueError` or another exception name (the file is not a valid service-account key). | Run the Firebase check below, fix the file, then recreate the Django container. Alerts are lost until it is fixed. |
| Container `unhealthy` or restarting after a deploy | The start-up commands failed: `migrate` cannot reach the database, a wrong or missing value in `.env.production`, or a code error. Start-up can also take longer than the 60 seconds the deploy waits. | Read the last 200 log lines (below). Wait one more minute and check again before you decide it failed. If the cause is not an obvious setting, roll back (see "Rollback"). |
| `ImportError` mentioning `MySQLdb` or `libmariadb` | The image has no MySQL client library. The current Dockerfile installs `libmariadb3` for it, so this means an old image, or a local machine without the MySQL driver. | On the server deploy or roll back to an image built from current `master`. On a laptop set `VITALS_DB_ENGINE` and `LARAVEL_DB_ENGINE` to `django.db.backends.dummy` before running tests, as CI does. |
| The `deploy` job fails at `docker compose config -q` | The compose file or `.env.production` has a syntax error. The failure happens **before** anything is stopped, so the service keeps running. The broken compose file has already been copied to the server. | Run the compose check below to see the error. Fix the file in the repository and push. Until then do not run other `docker compose` commands on the server. |
| HTTP **400** `No vitals provided` | The request has no usable monitored vital: only `device_id`, only `temperature_f`, or every value was missing, invalid or out of range. | Read `ignored_fields` in the response. Check the field names: `heart_rate`, `spo2`, `respiratory_rate` (not `respiration_rate`), `systolic_bp`, `diastolic_bp`. |
| HTTP **400** `Invalid vital value` | A value has the wrong type (text, a fraction for a whole-number field, `true`). | Read `errors` in the response and fix the caller. |
| Alert text is always the same fixed sentence | The model's suggestion is rejected or the model call fails, so the fixed fallback is used. The alert and the push still work. The response does not say which text was used. | Look in the logs for `Alert advice rejected` and `Alert advice generation failed`. Failures point to the OpenAI key, quota or timeout, or a model name that is no longer available (see "The alert suggestion model"). Test the key as in "Rotating the OpenAI key". |
| `analyze-patient` returns **404** | The patient, or the patient's readings, are not in the ClinGPT database. | The data comes from the Rex team's feed. Ask them to check that the patient and readings were written (`external_patient_ref` equal to the id). |
| `analyze-patient` returns **502** or **504** | The OpenAI call failed or timed out. | Check the logs for `OpenAI API Error` or `timeout`, the OpenAI status page, the key and quota. Callers may retry later. |
| Callers get connection errors for about a minute | A deploy or rollback is running (all containers restart). | Wait, then check health. Look at the GitHub Actions run. |

### Commands used in the table

Secret present on the server (prints `1` when the name exists; it never prints the value):

```bash
cd /home/deploy/ClinGPT
grep -c '^WEBHOOK_SHARED_SECRET=' .env.production
```

Firebase file check:

```bash
cd /home/deploy/ClinGPT
ls -ln firebase-service-account.json
docker exec inteam-ai-django ls -l /app/firebase-service-account.json
docker exec inteam-ai-django test -r /app/firebase-service-account.json && echo readable
```

`firebase-service-account.json` must be a **file** owned by uid 1000 (or readable by it). If it turned into a folder, remove the folder, copy the real key file in, and recreate the container.

Start-up problems:

```bash
docker logs --tail 200 inteam-ai-django 2>&1
docker inspect --format '{{.State.Health.Status}}' inteam-ai-django
```

Compose check (use `-q`; without it `docker compose config` prints every secret):

```bash
cd /home/deploy/ClinGPT
docker compose -f docker-compose.production.yml config -q
```

Local unit tests without MySQL (Windows PowerShell):

```powershell
$env:VITALS_DB_ENGINE="django.db.backends.dummy"
$env:LARAVEL_DB_ENGINE="django.db.backends.dummy"
python manage.py test apps.clin_gpt.tests.test_notifications apps.clin_gpt.tests.test_sensor_readings apps.clin_gpt.tests.test_endpoint_auth apps.clin_gpt.tests.test_alert_advice
```
## The alert suggestion model

The one-line suggestion in an alert is written by a language model, separate from the model that writes the `analyze-patient` report.

| Setting | Where | Value |
|---|---|---|
| `ALERT_ADVICE_MODEL` | `config/settings.py` | The pinned model name (the default in that file). |
| `ALERT_ADVICE_REASONING_EFFORT` | `config/settings.py` | `none` |
| `ALERT_ADVICE_TEMPERATURE` | `config/settings.py` | `0.2` |
| `OPENAI_MODEL` | `.env.production` (optional) | Model for the **patient report** only. It does not affect the alert suggestion. |

Rules:

- **Do not set `ALERT_ADVICE_MODEL` in `.env.production`.** The code uses the environment variable first when it is set, so a value there would override the pinned model without any review. On 2026-12-14 the variable was not present on the server.
- To change the model, change the default in `config/settings.py`, update the tests if needed, and deploy it like any code change.
- The call has a hard timeout of 4 seconds and is not retried. A slow or failing answer means the fixed fallback sentence is sent. Accepted answers are cached for 5 minutes for the same alert pattern, in each worker's memory.
- Only numeric vital values are sent to the model (no names, ids or free text).

When the model changes, re-check:

1. The new model accepts the three settings together (`reasoning_effort`, `temperature`, `max_completion_tokens`). If the API rejects one, every alert silently uses the fallback.
2. Its answers pass the service's checks: one line, English, at most 140 characters. Many `Alert advice rejected` warnings in the logs mean they do not.
3. Its normal response time is well under 4 seconds.
4. The unit tests pass (`apps.clin_gpt.tests.test_alert_advice`). They use a fake model, so they do **not** prove the real model works.
5. A live test with the **test phone**: send a critical reading (`heart_rate` 170). The `suggestion` in the response must be **different** from the two fixed fallback sentences below, and the logs must show no `Alert advice rejected` or `Alert advice generation failed` line.

The fixed fallback sentences (a suggestion equal to one of these means the fallback was used):

- Critical: `Stop what you are doing, sit down, and call your doctor or emergency services now.`
- Warning: `Sit down, rest, and check your reading again; contact your doctor if it stays abnormal or you feel worse.`

## Rebuilding the server from scratch

### What CI provides

- The tested Docker image, built and pushed to GitHub Container Registry on every push to `master`.
- `docker-compose.production.yml` and `scripts/init_pgvector.sql`, copied to the server on every deploy.
- The deploy and rollback automation, and the tests.

### What you must create by hand

1. **The server.** Linux with Docker Engine and the Docker Compose plugin. A `deploy` user with uid 1000 (the containers run as uid 1000, so the files below must be readable by that uid). The public key that matches the GitHub secret `SERVER_SSH_KEY` in that user's `authorized_keys`.
2. **The folder** `/home/deploy/ClinGPT` with the sub-folders `logs`, `media` and `staticfiles`, all owned by the `deploy` user.
3. **`.env.production`** in that folder, mode `600`, with every variable from "Required on the server". `DB_HOST` must be the name of the Postgres service in the compose file (`postgres`), and `POSTGRES_*` must match `DB_*`.
4. **`firebase-service-account.json`** in that folder (a new key from the Firebase console), mode `600`, owned by uid 1000. It must exist **before** the first start; if it is missing, Docker creates a folder with that name instead.
5. **The web server or proxy and TLS** that map the public host name to `127.0.0.1:8001`, and the DNS record. These are not part of this repository; recreate them from the server administrator's notes.
6. **The GitHub repository secrets** `SERVER_HOST`, `SERVER_USERNAME`, `SERVER_SSH_KEY`, `PROJECT_PATH`, `OPENAI_API_KEY`, and `SERVER_PORT` and `GHCR_PAT` if you use them (see "How a deploy works"), and the GitHub environment named `production`.
7. **The shared secret and callers.** Generate a new `WEBHOOK_SHARED_SECRET` (see "Rotating the webhook secret") and give it to the callers, or restore the old one.

### First start and checks

1. Push to `master`, or re-run the latest `CI/CD Pipeline` run. CI copies the compose file, pulls the image and starts the containers.
2. A new server starts with an **empty database**: Django creates the tables on start. The patients and readings that `analyze-patient` needs come from the Rex team's feed. The CI deployment does not back up the database, so decide who backs up the Postgres volume `clingpt_postgres_data` if the data matters.
3. Run the checks in "Health" and the live checks from `docs/API.md` (a critical reading for the test phone, a request without the secret returning 401, `GET http://localhost:8001/health/` on the server returning 200).


## Candidates for later cleanup

These were found during the Phase 7 dead-code review and deliberately left in place. Search the code again before removing any of them.

| Item | What was found |
|------|----------------|
| `get_categories()` in `apps/clin_gpt/services/rag_service.py` | No caller in the code. `docs/RAG_SYSTEM.md` shows it in an example. |
| `reload()` in `faiss_retrieval_service.py` and `ml_risk_prediction_service.py` | No caller in the code. Kept in case it is useful by hand. |
| Guideline retrieval (`retrieve_relevant_guidelines()` in `rag_service.py`) | No caller, so neither API endpoint uses RAG. |

With `RAG_ENABLED=True` (the default), the embedding model still loads when the report service is first created, although nothing retrieves guidelines. The guideline management commands are still in the repo, and the CI `test` job runs `populate_guidelines`.
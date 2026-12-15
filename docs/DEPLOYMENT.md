# Deployment

This is a short summary. The full procedures (deploy, rollback, environment variables, secrets, troubleshooting, rebuilding a server) are in [RUNBOOK.md](RUNBOOK.md). The pipeline itself is described in [CI_CD.md](CI_CD.md). The API contract is in [API.md](API.md).

## How a deploy happens

A push to `master` deploys automatically through `.github/workflows/deploy.yml`: tests, then image build, then deploy to the server. Nobody runs a deploy script by hand. A deploy restarts all ClinGPT containers, so even a docs-only push causes a short restart.

## Server layout

- Project folder on the server: `/home/deploy/ClinGPT` (the GitHub secret `PROJECT_PATH` points to it).
- Containers: `inteam-ai-django`, `inteam-ai-postgres`, `inteam-ai-redis`.
- The API listens on `127.0.0.1:8001` on the server. Health check on the server: `curl -fsS http://localhost:8001/health/`. The public address does not forward `/health/`.
- Files that exist only on the server, not in git: `.env.production` and the Firebase credentials file. CI does not create them.
- The server also hosts a separate project. Never edit, restart or inspect it from ClinGPT work.

## Rollback

Actions, then "Emergency Rollback", then the commit SHA to return to. See "Rollback" in [RUNBOOK.md](RUNBOOK.md).

## Never put in git or in a chat

The webhook secret, the OpenAI key, the Firebase credentials, `.env.production`, SSH keys and real FCM tokens. Use placeholders such as `<WEBHOOK_SHARED_SECRET>` in documents.
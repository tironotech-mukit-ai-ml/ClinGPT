# CI/CD

This is a short summary. Deploy, rollback, secrets and troubleshooting are described in detail in [RUNBOOK.md](RUNBOOK.md).

## Pipeline

The workflow is `.github/workflows/deploy.yml`.

- A push to `master` runs three jobs in order: `test`, then `build-and-push`, then `deploy`.
- A pull request runs only the `test` job.
- Every deploy restarts all ClinGPT containers, so even a docs-only push causes a short restart.

### Job `test`

Installs the dependencies, runs flake8, downloads the Spacy model, then runs:

- the unit tests: `python manage.py test apps.clin_gpt.tests.test_notifications apps.clin_gpt.tests.test_sensor_readings apps.clin_gpt.tests.test_endpoint_auth apps.clin_gpt.tests.test_alert_advice` (with dummy `VITALS_DB_ENGINE` and `LARAVEL_DB_ENGINE`);
- the Django migrations, the guideline population step and a local Django server;
- the integration script `test_clin_gpt.py`.

### Job `build-and-push`

Builds the Docker image and pushes it to the GitHub Container Registry (GHCR), tagged with the commit SHA.

### Job `deploy`

1. Copies `docker-compose.production.yml` and the init script to the server, into the folder given by the `PROJECT_PATH` secret (on server2 this is `/home/deploy/ClinGPT`).
2. Over SSH: pulls the image for the commit SHA, validates the compose file with `docker compose config -q`, and only then runs `docker compose down` and starts the containers.
3. Waits up to 60 seconds for `http://localhost:8001/health/` on the server.
4. Sends a deployment notification.

## What is not in git

`.env.production` and the Firebase credentials file exist only on the server. CI does not create them. See "Rebuilding the server from scratch" in [RUNBOOK.md](RUNBOOK.md).

## GitHub secrets used

`SERVER_SSH_KEY`, `GHCR_PAT`, `SERVER_HOST`, `SERVER_USERNAME`, `PROJECT_PATH` (deploy), and `OPENAI_API_KEY` (CI test steps). Values are never written in the repo or in this document.

## Rollback

Actions, then "Emergency Rollback", then the commit SHA to return to. Details: "Rollback" in [RUNBOOK.md](RUNBOOK.md).
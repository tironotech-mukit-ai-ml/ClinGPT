# Docker

This is a short summary. Operations (deploy, logs, rollback, troubleshooting) are in [RUNBOOK.md](RUNBOOK.md). The pipeline is in [CI_CD.md](CI_CD.md).

## Containers (production)

Production is started by `docker compose` from `docker-compose.production.yml`, which CI copies to the server on every deploy.

| Container | Role |
|---|---|
| `inteam-ai-django` | The API (Gunicorn). Listens on `127.0.0.1:8001` on the server. Runs as user `appuser` (uid 1000). |
| `inteam-ai-postgres` | PostgreSQL |
| `inteam-ai-redis` | Redis |

The Django image is `inteam-ai-service:latest`, built by CI and pulled from GHCR by commit SHA. The compose file is the source of truth for networks, volumes and mounts. Read it there instead of copying names into other documents.

Server-only files mounted into the Django container: `.env.production` (read by compose) and `firebase-service-account.json`, mounted read-only.

## Useful read-only commands (on the server)

```bash
docker ps
docker logs --tail 100 inteam-ai-django
curl -fsS http://localhost:8001/health/
docker system df
df -h /home/deploy
```

## Do not prune

Never run `docker system prune`, `docker image prune` or similar on the server. It also affects the other project that runs there.

## Local development

`docker-compose.yml` is the local setup. Local unit tests run without Docker; see the test command in [DEVELOPMENT.md](DEVELOPMENT.md).
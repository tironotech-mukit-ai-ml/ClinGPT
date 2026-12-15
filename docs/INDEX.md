# InTEAM AI Service - Documentation Index

Complete documentation for the InTEAM AI clinical decision support service.

---

## 📚 Documentation Structure

```
docs/
├── INDEX.md (this file)            - Documentation navigation
├── API.md                          - API contract: sensor-webhook, analyze-patient
├── RUNBOOK.md                      - Operations: deploy, rollback, secrets, logs
├── DEPLOYMENT.md                   - Production deployment with CI/CD
├── DEVELOPMENT.md                  - Local development setup
├── DOCKER_GUIDE.md                 - Docker configuration & commands
├── CI_CD.md                        - GitHub Actions pipeline details
├── RAG_SYSTEM.md                   - Clinical guidelines & RAG
├── GUARDRAILS.md                   - PHI protection & HIPAA compliance
└── TROUBLESHOOTING.md              - Common issues & solutions
```

---

## 🚀 Quick Start Guides

### For New Developers
1. **[DEVELOPMENT_GUIDE.md](DEVELOPMENT.md)** - Set up local environment
2. **[DOCKER_GUIDE.md](DOCKER.md)** - Understand Docker setup
3. **Test locally** - Run the unit tests (see [DEVELOPMENT_GUIDE.md](DEVELOPMENT.md#testing))

### For API Callers (Rex, mobile, Laravel, test teams)
1. **[API.md](API.md)** - The contract for `sensor-webhook` and `analyze-patient`

### For Operations (day-to-day)
1. **[RUNBOOK.md](RUNBOOK.md)** - Deploy, rollback, settings, secrets, logs, troubleshooting
### For DevOps / Deployment
1. **[DEPLOYMENT_GUIDE.md](DEPLOYMENT.md)** - Production deployment
2. **[CI-CD_GUIDE.md](CI_CD.md)** - Configure GitHub Actions
3. **[TROUBLESHOOTING.md](TROUBLESHOOTING.md)** - Fix deployment issues

### For System Administrators
1. **[DOCKER_GUIDE.md](DOCKER.md)** - Manage containers
2. **[DEPLOYMENT_GUIDE.md](DEPLOYMENT.md)** - Monitoring & maintenance
3. **[TROUBLESHOOTING.md](TROUBLESHOOTING.md)** - Debug issues

---

## 📖 Documentation Files

### Core Documentation

#### [API.md](API.md)
**API contract for the two endpoints**

Topics covered:
- Authentication with `X-Webhook-Secret`
- `sensor-webhook`: fields, ranges, responses, `notification_status`
- `analyze-patient`: report shape and errors
- curl and PowerShell examples
- Who sends what

**When to read**: Before integrating a client (Rex, mobile, Laravel) or writing API tests

#### [RUNBOOK.md](RUNBOOK.md)
**Operations guide for the ClinGPT server**

Topics covered:
- Architecture and the files that exist only on the server
- Deploy and rollback
- Environment variables and secret rotation
- Health, logs and failed pushes
- Troubleshooting and the server rebuild checklist

**When to read**: When deploying, changing a setting, rotating a secret or fixing an incident

#### [DEPLOYMENT_GUIDE.md](DEPLOYMENT.md)
**Production deployment guide with automated CI/CD**

Topics covered:
- Deployment architecture diagram
- Server setup & prerequisites
- GitHub secrets configuration
- Automated deployment flow
- Manual deployment steps
- Data persistence & backups
- Rollback procedures
- Troubleshooting deployment issues

**When to read**: Before deploying to production, when setting up CI/CD

---

#### [DEVELOPMENT_GUIDE.md](DEVELOPMENT.md)
**Local development setup and workflows**

Topics covered:
- Prerequisites (Python, Docker)
- Local environment setup
- Running development server
- Database migrations
- Testing workflows
- Code structure
- Adding new features

**When to read**: When starting development, adding new features

---

#### [DOCKER_GUIDE.md](DOCKER.md)
**Docker configuration, commands, and best practices**

Topics covered:
- Docker architecture
- Container management
- Volume management
- Network configuration
- Common Docker commands
- Troubleshooting Docker issues

**When to read**: When working with containers, debugging Docker issues

---

#### [CI-CD_GUIDE.md](CI_CD.md)
**GitHub Actions pipeline configuration**

Topics covered:
- CI/CD workflow explanation
- Test phase configuration
- Build & push phase
- Deploy phase
- GitHub secrets setup
- Workflow triggers
- Pipeline optimization

**When to read**: When modifying CI/CD pipeline, troubleshooting deployments

---

### Feature Documentation

#### [RAG_SYSTEM.md](RAG_SYSTEM.md)
**Retrieval-Augmented Generation for clinical guidelines**

Topics covered:
- RAG architecture
- Clinical guidelines database
- Vector embeddings (pgvector)
- Sentence transformers
- Query flow
- Adding new guidelines
- Performance optimization

**When to read**: Understanding how clinical recommendations work

---

#### [GUARDRAILS.md](GUARDRAILS.md)
**PHI protection and HIPAA compliance**

Topics covered:
- PHI detection system
- Spacy NER models
- Redaction policies
- PHI logging
- HIPAA compliance
- Testing PHI detection
- Custom entity types

**When to read**: Understanding privacy protection, compliance requirements

---

### Reference Documentation

#### [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
**Common issues and solutions**

Topics covered:
- Deployment failures
- Container issues
- Database problems
- Network errors
- Test failures
- Performance issues

**When to read**: When encountering errors or issues

---

## 🎯 Common Tasks

### Running Tests

```bash
# Unit tests (no OpenAI cost, no Docker needed). These are the tests CI runs.
export VITALS_DB_ENGINE=django.db.backends.dummy LARAVEL_DB_ENGINE=django.db.backends.dummy
python manage.py test apps.clin_gpt.tests.test_notifications apps.clin_gpt.tests.test_sensor_readings apps.clin_gpt.tests.test_endpoint_auth apps.clin_gpt.tests.test_alert_advice

# Integration script against a running server (CI runs it too)
python test_clin_gpt.py

# Smoke tests against the local Docker stack (no OpenAI cost)
python test_full_system.py
```

See: [DEVELOPMENT_GUIDE.md](DEVELOPMENT.md#testing)

---
### Deploying to Production

```bash
# Automated: a push to master runs the CI/CD pipeline
git push origin master
```

To undo a deploy, run the **Emergency Rollback** workflow in GitHub Actions. See [RUNBOOK.md](RUNBOOK.md#deploy-and-rollback) and [DEPLOYMENT_GUIDE.md](DEPLOYMENT.md#deployment-flow).

---
### Managing Containers

```bash
# View running containers
docker ps --filter "name=inteam-ai-"

# View logs
docker logs -f inteam-ai-django

# Restart service
docker restart inteam-ai-django

# Stop all services
docker compose -f docker-compose.production.yml down
```

See: [DOCKER_GUIDE.md](DOCKER_GUIDE.md#common-commands)

---

### Database Operations

```bash
# Run migrations
docker exec inteam-ai-django python manage.py migrate

# Populate clinical guidelines
docker exec inteam-ai-django python manage.py populate_guidelines

# Backup database
docker exec inteam-ai-postgres pg_dump -U ryhan inteam_ai > backup.sql

# Check guideline count
docker exec inteam-ai-django python -c "from apps.clin_gpt.models import ClinicalGuideline; print(ClinicalGuideline.objects.count())"
```

See: [DEPLOYMENT_GUIDE.md](DEPLOYMENT.md#database-maintenance)

---

## 📊 System Architecture

### High-Level Overview

Two callers use one service. Every request is checked for the `X-Webhook-Secret` header first.

- **Rex API** sends sensor readings: `POST /api/v1/clin-gpt/sensor-webhook/`. An abnormal reading makes the service send one push notification through Firebase Cloud Messaging to the `fcm_token` in the request.
- **Laravel EMR** asks for a patient report: `GET /api/v1/clin-gpt/analyze-patient/<patient_id>/`. The service reads the patient's latest stored reading from PostgreSQL and builds the report with OpenAI.
- The service runs as three containers (Django on port 8001, PostgreSQL with pgvector on 5433, Redis on 6379), all bound to localhost.

See the request flows in the [README](../README.md#core-request-flow), the contract in [API.md](API.md) and the server layout in [RUNBOOK.md](RUNBOOK.md#architecture).

---
## 🔐 Security & Compliance

### PHI Protection
- **Automatic PHI detection** using Spacy NER models
- **Redaction** of sensitive information before logging
- **Audit trail** of all PHI detections

See: [GUARDRAILS.md](GUARDRAILS.md)

### HIPAA Compliance
- No PHI stored in logs
- All API requests authenticated
- Secure Docker networking (localhost-only ports)
- Encrypted data at rest (optional: configure encryption)

---

## 📈 Performance & Scalability

### Current Configuration
- **Workers**: 3 Gunicorn workers with 2 threads each
- **Timeout**: 120 seconds for long-running AI requests
- **Cache**: Redis for response caching
- **Database**: PostgreSQL with pgvector for fast similarity search

### Optimization Tips
- Increase workers for higher concurrency
- Enable result caching for repeated queries
- Use batch processing for guideline updates
- Monitor memory usage and adjust accordingly

See: [DEPLOYMENT_GUIDE.md](DEPLOYMENT.md#monitoring--maintenance)

---

## 🧪 Testing Guide

### Test Types

| Test | Needs | What it checks |
|------|-------|----------------|
| Unit tests (`manage.py test ...`) | Python only (no Docker, no OpenAI) | The two endpoints, authentication, notifications and the alert suggestion. CI runs these. |
| `test_clin_gpt.py` | A running server on `localhost:8001` and `OPENAI_API_KEY` | Health check, OpenAI connectivity and the two endpoints. CI runs this too. |
| `test_scripts/` layers 1 to 3 and `test_full_system.py` | The local Docker stack running | Containers, database, models, health check and the API. |

### Running Tests

```bash
# Unit tests (set the two dummy engines first)
export VITALS_DB_ENGINE=django.db.backends.dummy LARAVEL_DB_ENGINE=django.db.backends.dummy
python manage.py test apps.clin_gpt.tests.test_notifications apps.clin_gpt.tests.test_sensor_readings apps.clin_gpt.tests.test_endpoint_auth apps.clin_gpt.tests.test_alert_advice

# Integration script (the server must be running)
python test_clin_gpt.py

# Smoke tests against the Docker stack (each layer runs on its own)
bash test_scripts/test_layer1_infrastructure.sh
bash test_scripts/test_layer2_application.sh
bash test_scripts/test_layer3_integration.sh
python test_full_system.py
```

See: [DEVELOPMENT_GUIDE.md](DEVELOPMENT.md#testing)

---
## 🆘 Getting Help

### Documentation Not Clear?
1. Check [TROUBLESHOOTING.md](TROUBLESHOOTING.md) for common issues
2. Search for error messages in documentation
3. Check Docker logs: `docker logs inteam-ai-django`

### Found a Bug?
1. Check if it's a known issue in [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
2. Reproduce locally if possible
3. Report with logs and steps to reproduce

### Need a New Feature?
1. Review [DEVELOPMENT_GUIDE.md](DEVELOPMENT.md) for code structure
2. Write tests first (TDD approach)
3. Submit PR with documentation updates

---

## 📝 Documentation Maintenance

### When to Update Docs
- ✅ Adding new features
- ✅ Changing deployment process
- ✅ Fixing bugs that others might encounter
- ✅ Improving performance or security
- ✅ Updating dependencies

### Documentation Standards
- **Clear headings** with descriptive titles
- **Code examples** for all commands
- **Diagrams** for complex architectures (ASCII art)
- **Cross-references** to related documentation
- **Version information** at bottom of each file

---

## 🔗 External Resources

- **Django Documentation**: https://docs.djangoproject.com/
- **Docker Documentation**: https://docs.docker.com/
- **PostgreSQL + pgvector**: https://github.com/pgvector/pgvector
- **OpenAI API**: https://platform.openai.com/docs
- **Spacy NLP**: https://spacy.io/
- **Sentence Transformers**: https://www.sbert.net/

---

## 📄 License & Support

- **License**: Proprietary (InTEAM Health)
- **Repository**: https://github.com/md-ryhan-uddin/inteam-ai-service
- **Container Registry**: https://ghcr.io/md-ryhan-uddin/inteam-ai-service

---

**Documentation Version**: 2.0
**Last Updated**: 2025-11-13
**Covers**: CI/CD deployment, GHCR integration, automated testing

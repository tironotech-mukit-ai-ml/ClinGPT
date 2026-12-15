# InTEAM AI Service

> **Production-grade Django REST API** providing **AI-powered clinical decision support** with PHI protection and evidence-based recommendations for the InTEAM medical EMR system.

## 📚 Documentation

**Complete documentation available in [docs/](docs/INDEX.md)**

| Guide | Description |
|-------|-------------|
| **[INDEX](docs/INDEX.md)** | 📖 Start here - Complete navigation |
| **[API](docs/API.md)** | API contract: sensor-webhook and analyze-patient |
| **[RUNBOOK](docs/RUNBOOK.md)** | Operations: deploy, rollback, secrets, logs, troubleshooting |
| **[DEPLOYMENT_GUIDE](docs/DEPLOYMENT.md)** | 🚀 Production deployment with CI/CD |
| **[DEVELOPMENT_GUIDE](docs/DEVELOPMENT.md)** | 💻 Local development setup |
| **[DOCKER_GUIDE](docs/DOCKER.md)** | 🐳 Container management |
| **[CI-CD_GUIDE](docs/CI_CD.md)** | ⚙️ GitHub Actions pipeline |
| **[RAG_SYSTEM](docs/RAG_SYSTEM.md)** | 🔍 Clinical guidelines & vector search |
| **[GUARDRAILS](docs/GUARDRAILS.md)** | 🛡️ PHI protection & HIPAA compliance |
| **[TROUBLESHOOTING](docs/TROUBLESHOOTING.md)** | 🔧 Common issues & solutions |

## Overview

A **HIPAA-compliant** clinical analysis service that intelligently combines:

- **🛡️ PHI Guardrails**: Automatic detection and redaction of Protected Health Information using Microsoft Presidio
- **📚 RAG System**: Evidence-based recommendations from 60+ clinical guidelines (AHA, ACC, ADA, IDSA, KDIGO, WHO)
- **🧠 AI Analysis**: GPT-4 powered clinical insights with confidence scoring
- **🔍 Vector Search**: Semantic similarity using pgvector in PostgreSQL
- **⚡ Performance**: Singleton pattern, Redis caching, optimized for production

**Key Stats:**
- **18+ PHI entity types** detected (names, SSN, phone, dates, locations, medical IDs)
- **20 clinical guidelines** pre-loaded with vector embeddings
- **384-dimensional** semantic search vectors
- **3-stage** automated CI/CD pipeline with Docker deployment

## System Architecture

### Core Request Flow

Two requests reach the service. Both are checked for the `X-Webhook-Secret` header first.

**1. Sensor webhook (alerts)** - called by the Rex API for each new sensor reading:

```
Rex API
  |  POST /api/v1/clin-gpt/sensor-webhook/   (device_id, vitals, fcm_token)
  v
Check secret -> validate vitals -> Rule Engine (fixed thresholds)
  |
  +-- nothing abnormal --> 200, notification_status = not_required
  |
  +-- alert --> one-line suggestion for the patient (language model, fixed fallback sentence)
                -> one push notification (Firebase Cloud Messaging) to the fcm_token in the request
                -> 200 with notification_status = sent / failed / skipped
```

**2. Patient report** - called by the Laravel EMR:

```
Laravel EMR
  |  GET /api/v1/clin-gpt/analyze-patient/<patient_id>/
  v
Check secret -> find the patient and the latest reading (PostgreSQL: patients, vital_readings)
  -> cached report for this reading? return it (cached for 1 hour)
  -> validation -> Rule Engine -> normalization -> similar cases (FAISS) -> risk model
  -> report context -> language model report (PHI guardrails on input and output)
  -> 200 with the report
```

The webhook does not store readings. The patient and reading data used by the report is written to the ClinGPT database by the Rex team's data feed.

### Supporting Infrastructure

- **PostgreSQL 16 + pgvector** (port 5433, localhost only): tables `patients`, `vital_readings`, `clinical_guidelines`, `phi_detection_logs`.
- **Redis 7** (port 6379, localhost only): the container runs, but the cache is kept in each worker's memory unless `CACHE_BACKEND` is set.
- **OpenAI** (alert suggestion and patient report) and **Firebase Cloud Messaging** (push) are called from the service.

### Production Deployment Architecture

The service runs as three Docker containers (`inteam-ai-django` on port 8001, `inteam-ai-postgres`, `inteam-ai-redis`) on one server, all bound to `127.0.0.1`. A web server or proxy in front of it (not part of this repository) terminates TLS and forwards the public host name to port 8001. Laravel and the Rex API call ClinGPT; ClinGPT does not call them. Details, the files that exist only on the server, and the rebuild checklist are in [docs/RUNBOOK.md](docs/RUNBOOK.md).

### CI/CD Pipeline

A push to `master` runs three jobs from `.github/workflows/deploy.yml`:

1. **test** - flake8, unit tests, migrations and the integration script. A pull request runs only this job.
2. **build-and-push** - builds the Docker image and pushes it to GitHub Container Registry (tags: `latest`, full SHA, short SHA).
3. **deploy** - copies `docker-compose.production.yml` to the server, pulls the image by SHA, validates the compose file, restarts the containers and waits up to 60 seconds for `/health/`.

There is no automatic rollback. To go back to an earlier version, run the **Emergency Rollback** workflow in GitHub Actions with the commit SHA (see [docs/RUNBOOK.md](docs/RUNBOOK.md)).

## Quick Start

### Prerequisites
- Docker & Docker Compose
- OpenAI API key

### Option 1: Automated Setup (Recommended)
```bash
# 1. Copy environment file
cp .env.example .env

# 2. Edit .env and add your OPENAI_API_KEY
nano .env

# 3. Run automated setup
make setup-docker
```

That's it! This will:
- Start all Docker services
- Install Spacy model for PHI detection
- Run database migrations
- Populate clinical guidelines

### Option 2: Step-by-Step Makefile
```bash
# 1. Setup environment file
cp .env.example .env
nano .env  # Add your OPENAI_API_KEY

# 2. Complete setup
make setup-docker
```

### Option 3: Manual Setup
```bash
# 1. Setup environment
cp .env.example .env
# Edit .env and add your OPENAI_API_KEY

# 2. Start services
docker-compose up -d

# 3. Setup database
docker-compose exec -T django python manage.py migrate
docker-compose exec -T django python manage.py populate_guidelines
```

### Spacy Model Installation

The Spacy model is **automatically installed** during Docker build. If you need to reinstall it:

```bash
# Using Makefile (easiest)
make install-spacy

# Using Python script directly
python scripts/install_spacy.py

# Direct command
docker-compose exec -T -u root django python -m spacy download en_core_web_lg
docker-compose restart django
```

### 4. Test API

Set `WEBHOOK_SHARED_SECRET` in `.env`, restart the `django` service, then:

```bash
curl http://localhost:8001/health/

curl -X POST http://localhost:8001/api/v1/clin-gpt/sensor-webhook/ \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Secret: <WEBHOOK_SHARED_SECRET>" \
  -d '{"device_id": "test-1", "heart_rate": 72}'
```

A normal reading returns `"notification_status": "not_required"` and sends no push. More examples (including Windows PowerShell) are in [docs/API.md](docs/API.md).

## Services

### Development Environment

| Service | Port | Description | Technology |
|---------|------|-------------|------------|
| Django  | 8001 | REST API service | Python 3.11, Django 4.2, Gunicorn |
| PostgreSQL | 5433 | Database with pgvector | PostgreSQL 15 + pgvector extension |
| Redis | 6380 | Cache layer | Redis 7 Alpine |

### Production Environment

| Service | Port | Description | Technology |
|---------|------|-------------|------------|
| Django  | 8001 (localhost) | REST API service | Gunicorn: 3 workers × 2 threads |
| PostgreSQL | 5433 (localhost) | Optimized database | PostgreSQL 16 + pgvector, 256MB shared buffers |
| Redis | 6379 (localhost) | Persistent cache | Redis 7 with AOF + RDB |

**Note:** Production ports are bound to `127.0.0.1` (localhost-only) for security. Access is through the reverse proxy in front of the service (see docs/RUNBOOK.md).

## Key Features

### Guardrails (PHI Protection)
- Detects 18+ PHI entity types (names, SSN, phone, dates, locations, etc.)
- Automatic redaction before OpenAI
- Output scanning for PHI leaks
- Audit logging in database
- HIPAA compliance features

### RAG (Clinical Guidelines)
- 20 pre-loaded clinical guidelines
- Vector embeddings (384 dimensions)
- Semantic search using pgvector
- Evidence-based recommendations
- Sources: AHA, ACC, ADA, IDSA, KDIGO, etc.

### AI Analysis
- GPT-4 powered insights
- Risk level assessment
- Confidence scoring
- Token usage tracking
- Response caching

## API Endpoints

The service has an open health check and two endpoints that need the header `X-Webhook-Secret` (the value of `WEBHOOK_SHARED_SECRET`). Without it they return HTTP 401. The complete contract (fields, ranges, responses, errors, examples) is in [docs/API.md](docs/API.md).

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health/` | Liveness check (no secret needed) |
| POST | `/api/v1/clin-gpt/sensor-webhook/` | One sensor reading. If a monitored vital is abnormal, sends one push notification to the `fcm_token` in the request. |
| GET | `/api/v1/clin-gpt/analyze-patient/<patient_id>/` | Full AI vitals report for one patient, from the latest stored reading. Called by the Laravel EMR. |

### Sensor webhook

```
POST /api/v1/clin-gpt/sensor-webhook/
Content-Type: application/json
X-Webhook-Secret: <WEBHOOK_SHARED_SECRET>

{"device_id": "9090", "fcm_token": "<FCM_TOKEN>", "patient_id": 123, "heart_rate": 170}
```

Only `device_id` is required; every vital is optional. The response has `success`, `device_id`, `patient_id`, `highest_severity`, `suggestion`, `notification`, `notification_status`, `notification_error`, `ignored_fields` and `timestamp`. HTTP 200 does not mean the push arrived: check `notification_status`.

### Patient report

```
GET /api/v1/clin-gpt/analyze-patient/<patient_id>/
X-Webhook-Secret: <WEBHOOK_SHARED_SECRET>
```

Returns `{"success": true, "data": {...}}` with the report (`summary`, `concerns`, `recommendations`, `risk_level`, `confidence`) and the Rule Engine and risk-model results. Returns 404 when the patient or the patient's readings are not in the ClinGPT database.

## Environment Variables

```bash
# Full list: .env.example. Server settings: docs/RUNBOOK.md

# Django
DEBUG=False
SECRET_KEY=your-secret-key
ALLOWED_HOSTS=localhost,127.0.0.1,your-domain.com

# OpenAI
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini

# API authentication (both endpoints)
WEBHOOK_SHARED_SECRET=<WEBHOOK_SHARED_SECRET>

# Database (Docker)
POSTGRES_DB=inteam_ai
POSTGRES_USER=inteam_ai_user
POSTGRES_PASSWORD=secure-password

# Guardrails
GUARDRAILS_ENABLED=True
GUARDRAILS_LOG_PHI_DETECTIONS=True

# RAG (Retrieval-Augmented Generation)
RAG_ENABLED=True
RAG_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
RAG_EMBEDDING_DIMENSION=384
RAG_TOP_K_RESULTS=5
RAG_SIMILARITY_THRESHOLD=0.3  # 0.3 = balanced, 0.5 = strict, 0.2 = permissive
```

**Note:** RAG uses a singleton pattern for optimal performance. The embedding model loads once on first request (~5 seconds) and is reused for all subsequent requests.

## Common Commands

### Using Makefile (Recommended)
```bash
# Setup
make setup-docker        # Complete setup for Docker
make install-spacy       # Install Spacy model

# Docker Operations
make up                  # Start services
make down                # Stop services
make restart             # Restart services
make rebuild             # Rebuild and restart (remember to reinstall Spacy!)
make logs                # View all logs
make logs-django         # View Django logs only

# Database
make migrate             # Run migrations
make populate            # Populate guidelines
make db-shell            # Open PostgreSQL shell
make db-status           # Show database status

# Testing
make test                # Run Django unit tests
make test-full           # Run comprehensive system tests (READ-ONLY, safe for production)
make test-api            # Test API endpoint
make health              # Check health endpoint

# Cleanup
make clean               # Stop and remove volumes
make clean-all           # Remove everything including images

# Help
make help                # Show all commands
```

### Using Docker Compose Directly
```bash
# Start all services
docker-compose up -d

# View logs
docker-compose logs -f django

# Check status
docker-compose ps

# Restart service
docker-compose restart django

# Stop all
docker-compose down

# Rebuild after code changes
docker-compose up -d --build
# ⚠️ After rebuild, reinstall Spacy: make install-spacy

# Run management commands
docker-compose exec -T django python manage.py <command>
```

## Project Structure

```
inteam-ai-service/
├── apps/
│   └── clin_gpt/
│       ├── models.py              # ClinicalGuideline, PHIDetectionLog
│       ├── views.py               # API endpoints
│       ├── serializers.py         # Request/response schemas
│       ├── services/
│       │   ├── openai_service.py  # Main orchestrator
│       │   ├── phi_guardrail.py   # PHI detection/redaction
│       │   └── rag_service.py     # Vector search
│       └── management/commands/
│           ├── populate_guidelines.py
│           └── setup_guardrails_rag.py
├── config/
│   ├── settings.py                # Django configuration
│   ├── urls.py                    # URL routing
│   └── wsgi.py                    # WSGI entry point
├── data/
│   └── sample_guidelines.json     # 20 clinical guidelines
├── docs/                          # Additional documentation
│   ├── DEPLOYMENT_GUIDE.md        # Deployment instructions
│   ├── DEVELOPMENT_GUIDE.md       # Local development setup
│   ├── DOCKER_GUIDE.md            # Docker configuration details
│   ├── CI-CD_GUIDE.md             # CI/CD pipeline guide
│   ├── RAG_SYSTEM.md              # RAG system and vector search
│   └── GUARDRAILS.md              # PHI protection and compliance
├── Dockerfile                     # Production image
├── docker-compose.yml             # Service orchestration
├── Makefile                       # Automation commands
├── requirements.txt               # Python dependencies
├── scripts/
│   └── install_spacy.py           # Spacy model installation
├── tests/
│   ├── test_api.py                # API endpoint tests
│   ├── test_guardrails.py         # PHI guardrails tests
│   └── test_rag.py                # RAG system tests
└── .env.example                   # Environment variable template
```

## Testing

### Comprehensive System Tests (`test_full_system.py`)

The test suite validates all system components and is **READ-ONLY** - safe for production databases.

**What it tests:**
- ✅ Docker services health (django, postgres, redis)
- ✅ Spacy model loading
- ✅ Database connectivity and data
- ✅ API endpoints (health, analysis)
- ✅ PHI detection and redaction
- ✅ RAG system (clinical guidelines)
- ✅ PHI logging to database
- ✅ Makefile commands

**What it does NOT do:**
- ❌ Delete any existing data
- ❌ Modify existing records
- ❌ Drop or truncate tables
- ❌ Change configuration

**What it DOES add:**
- ➕ Creates 4-5 new PHI detection log entries during testing
- ➕ Uses test patient data (not real PHI)

**Usage:**
```bash
# Run all tests (will prompt for confirmation)
make test-full

# Or run directly
python test_full_system.py

# In CI/CD (auto-proceeds without prompt)
CI=true python test_full_system.py
```

**Output:** Test results are printed to terminal with detailed status and summary.

## Documentation

- [docs/INDEX.md](docs/INDEX.md) - Start here: index of all documentation
- [docs/API.md](docs/API.md) - API contract for the two endpoints
- [docs/RUNBOOK.md](docs/RUNBOOK.md) - Operations: deploy, rollback, secrets, logs, troubleshooting
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) - Production deployment with CI/CD
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) - Local development setup
- [docs/DOCKER.md](docs/DOCKER.md) - Docker configuration details
- [docs/CI_CD.md](docs/CI_CD.md) - CI/CD pipeline and GitHub Actions
- [docs/RAG_SYSTEM.md](docs/RAG_SYSTEM.md) - RAG system and vector search
- [docs/GUARDRAILS.md](docs/GUARDRAILS.md) - PHI protection and compliance
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) - Common issues and solutions

## Troubleshooting

### API returns "Internal Server Error" or timeouts
**Cause**: Spacy model is missing

**Solution**:
```bash
# Easiest way
make install-spacy

# Or using Python script
python scripts/install_spacy.py

# Or direct command
docker-compose exec -T -u root django python -m spacy download en_core_web_lg
docker-compose restart django
```

### Services won't start
```bash
docker-compose logs
docker-compose down -v && docker-compose up -d
```

### Spacy model missing (PHI detection fails)
```bash
docker-compose exec -T -u root django python -m spacy download en_core_web_lg
docker-compose restart django
```

### Guidelines not returning
```bash
docker-compose exec -T django python manage.py populate_guidelines
```

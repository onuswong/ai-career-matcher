# AI Career Matcher - Self-Hosted RAG & Job Evaluation Pipeline

[![CI](https://github.com/onuswong/ai-career-matcher/actions/workflows/ci.yml/badge.svg)](https://github.com/onuswong/ai-career-matcher/actions/workflows/ci.yml)

A containerized **Python / FastAPI** service that ingests multilingual job descriptions (English & Traditional Chinese), deduplicates postings via **Redis**, retrieves and stores semantic embeddings in **Qdrant**, evaluates candidate-role alignment through **Dify + local Ollama LLMs**, and sends structured high-match alerts via **n8n & Telegram**.

## Architecture

```mermaid
flowchart LR
    A[Gmail Job Alerts / Manual Submit] --> B[n8n Scheduler]
    B --> C[FastAPI Service :18080]
    C --> H[URL Canonicalizer & JD Hydrator]
    H --> F[(Redis MD5 Dedup Cache)]
    C --> O[Ollama bge-m3 Embeddings]
    O --> D[(Qdrant Vector DB)]
    C --> G[Dify Scoring Workflow]
    G -->|Score >= 70| Q[Ollama qwen2.5:7b Structured JSON]
    Q --> T[Telegram Alert]
    B -.-> E[(PostgreSQL Metadata)]
```

## Key Engineering & Guardrail Design

- **Compliance-first ingestion (No aggressive portal scraping):** Combines passive Gmail Alert ingestion with lightweight URL canonicalization and JSON-LD/DOM hydration (`app/jd_fetcher.py`) plus a manual `/submit` web form for protected portals.
- **False-negative guardrail on partial JDs:** When a posting cannot be hydrated and remains under 400 characters, `app/pipeline_service.py` explicitly emits a warning inside `workload_red_flags` instead of reporting "no red flags".
- **Structured, grounded JSON output:** Generates `cv_adjustments`, `application_intro`, `missing_skills`, `workload_red_flags`, and candidate-perspective `interview_probing_questions` for postings meeting `MIN_CV_TAILOR_SCORE` (default `70`).
- **Zero-leak configuration & CI-friendly lazy initialization:** All secrets, endpoints, and thresholds load via `app/config.py` with `@lru_cache` clients; `/health` exposes only `alert_email_configured` (boolean), never a raw email address.

## Project Structure

```text
ai-career-matcher/
├── .github/workflows/ci.yml          # GitHub Actions pytest CI (Python 3.11)
├── app/
│   ├── api.py                        # FastAPI routes (/health, /jobs/ingest, /submit)
│   ├── config.py                     # Environment configuration
│   ├── schemas.py                    # Pydantic request/response models
│   ├── jd_fetcher.py                 # Redirect resolver, URL canonicalizer & JD hydrator
│   └── pipeline_service.py           # Redis dedup, Qdrant upsert, Ollama & Dify orchestration
├── evals/
│   ├── eval_retrieval.py             # Lightweight RAG retrieval eval scaffold
│   └── golden_cases.json             # Sample eval cases
├── tests/
│   └── test_api.py                   # Fully mocked API, guardrail & URL tests (7 cases)
├── workflows/
│   └── n8n_workflow.example.json     # Sanitized n8n pipeline template
├── Dockerfile                        # Python 3.11 slim image (non-root user)
├── docker-compose.yml                # Portable stack (api, redis, qdrant, postgres, n8n)
├── pytest.ini
├── requirements.txt
└── .env.example
```

## API Endpoints

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Service liveness check (returns `alert_email_configured` boolean only) |
| `POST` | `/jobs/ingest` | Canonicalize/hydrate URL (if short snippet), deduplicate in Redis, embed, score, and store in Qdrant |
| `GET` | `/submit` | Built-in HTML form for manual full-JD analysis and structured review |

## Quick Start

### 1. Configure Environment
```bash
cp .env.example .env
# Fill in DIFY_API_KEY, DIFY_API_URL, OLLAMA_URL, and Postgres credentials.
```
Ensure **Ollama** (`bge-m3:latest` and `qwen2.5:7b`) and your **Dify** scoring workflow are reachable from the container (`host.docker.internal` by default).

### 2. Launch with Docker Compose
```bash
docker compose up -d --build
curl http://localhost:18080/health
```
- Manual submission UI: `http://localhost:18080/submit`
- n8n workflow editor: `http://localhost:5678` (import `workflows/n8n_workflow.example.json` and bind your own Gmail & Telegram credentials)
- Qdrant API: `http://localhost:6333`

### 3. Run Unit Tests Locally (No External Services Required)
```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt pytest
pytest -v
```

## Security Notes
- Never commit `.env`, personal CVs, or real n8n credentials.
- Before deploying publicly, place `n8n` and the FastAPI service behind authentication / a reverse proxy or private mesh network (e.g., VPN).
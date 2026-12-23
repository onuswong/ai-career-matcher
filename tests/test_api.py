from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.api import app
from app.jd_fetcher import canonicalize_job_url

client = TestClient(app)


def test_health_check_does_not_leak_personal_email():
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert "alert_email_configured" in body
    assert "@" not in res.text


def test_submit_page_renders_html():
    res = client.get("/submit")
    assert res.status_code == 200
    assert "Manual Job / JD Matcher" in res.text


def test_ingest_rejects_empty_required_fields():
    res = client.post(
        "/jobs/ingest",
        json={"job_title": "", "job_url": "", "jd_text": ""},
    )
    assert res.status_code == 422


@patch("app.pipeline_service.get_qdrant_client")
@patch("app.pipeline_service.get_redis_client")
def test_ingest_skips_duplicate_job(mock_get_redis, mock_get_qdrant):
    mock_redis = MagicMock()
    mock_redis.exists.return_value = 1
    mock_get_redis.return_value = mock_redis

    res = client.post(
        "/jobs/ingest",
        json={
            "job_title": "AI Developer I",
            "company": "Example Corp",
            "job_url": "gmail://msg-duplicate-001",
            "jd_text": "Python FastAPI RAG Qdrant pipeline engineer role.",
            "skip_if_seen": True,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "skipped_duplicate"
    mock_get_qdrant.return_value.upsert.assert_not_called()


@patch("app.pipeline_service.generate_cv_and_intro", new_callable=AsyncMock)
@patch("app.pipeline_service.score_job_with_dify", new_callable=AsyncMock)
@patch("app.pipeline_service.get_embedding", new_callable=AsyncMock)
@patch("app.pipeline_service.get_qdrant_client")
@patch("app.pipeline_service.get_redis_client")
def test_ingest_high_match_runs_full_pipeline(
    mock_get_redis,
    mock_get_qdrant,
    mock_embed,
    mock_dify,
    mock_cv_gen,
):
    mock_redis = MagicMock()
    mock_redis.exists.return_value = 0
    mock_get_redis.return_value = mock_redis

    mock_qdrant = MagicMock()
    mock_qdrant.get_collections.return_value.collections = []
    mock_get_qdrant.return_value = mock_qdrant

    mock_embed.return_value = [0.1, 0.2, 0.3, 0.4]
    mock_dify.return_value = {
        "match_score": 85,
        "hallucination_warning": "false",
        "result_json": '{"summary": "Strong Python, FastAPI, and RAG alignment."}',
    }
    mock_cv_gen.return_value = {
        "cv_adjustments": "- Highlight FastAPI + Qdrant RAG architecture",
        "application_intro": "Experienced Python & AI application developer.",
        "missing_skills": ["Kubernetes production ops"],
        "workload_red_flags": ["Scope Creep: Combines AI dev with 24/7 L1 support"],
        "interview_probing_questions": [
            "Is there a dedicated infra/SRE team supporting production deployments?",
            "What is the split between AI feature delivery and legacy maintenance?",
        ],
    }

    long_jd = "Build production RAG pipelines using Python, FastAPI, Qdrant, and Docker. " * 15
    res = client.post(
        "/jobs/ingest",
        json={
            "job_title": "AI Application Engineer",
            "company": "Enterprise HK",
            "job_url": "https://hk.jobsdb.com/job/99887766",
            "jd_text": long_jd,
            "skip_if_seen": True,
        },
    )

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ingested"
    assert body["match_score"] == 85
    assert "Kubernetes production ops" in body["missing_skills"]
    assert len(body["interview_probing_questions"]) == 2
    mock_qdrant.create_collection.assert_called_once()
    mock_qdrant.upsert.assert_called_once()
    mock_redis.set.assert_called_once()


@patch("app.api.hydrate_job_from_url", new_callable=AsyncMock)
@patch("app.pipeline_service.score_job_with_dify", new_callable=AsyncMock)
@patch("app.pipeline_service.get_embedding", new_callable=AsyncMock)
@patch("app.pipeline_service.get_qdrant_client")
@patch("app.pipeline_service.get_redis_client")
def test_short_unhydrated_jd_triggers_red_flag_guardrail(
    mock_get_redis,
    mock_get_qdrant,
    mock_embed,
    mock_dify,
    mock_hydrate,
):
    mock_redis = MagicMock()
    mock_redis.exists.return_value = 0
    mock_get_redis.return_value = mock_redis

    mock_qdrant = MagicMock()
    mock_qdrant.get_collections.return_value.collections = []
    mock_get_qdrant.return_value = mock_qdrant

    mock_hydrate.return_value = {
        "job_title": "AI Engineer",
        "company": "Protected Portal Co",
        "job_url": "https://hk.jobsdb.com/job/12345678",
        "jd_text": "Short alert snippet only.",
        "jd_hydrated": False,
    }
    mock_embed.return_value = [0.5, 0.5]
    mock_dify.return_value = {"match_score": 78, "result_json": "{}"}

    res = client.post(
        "/jobs/ingest",
        json={
            "job_title": "Untitled Job Alert",
            "company": "From Alert Email",
            "job_url": "https://hk.jobsdb.com/job/12345678?utm_source=email",
            "jd_text": "Short alert snippet only.",
        },
    )

    assert res.status_code == 200
    body = res.json()
    assert body["jd_hydrated"] is False
    assert any("Full JD not fetched" in flag for flag in body["workload_red_flags"])


def test_canonicalize_job_urls():
    assert (
        canonicalize_job_url(
            "https://hk.jobsdb.com/hk/en/job/ai-engineer-96350526?utm_source=alert&ref=1"
        )
        == "https://hk.jobsdb.com/job/96350526"
    )
    assert (
        canonicalize_job_url(
            "https://www.linkedin.com/comm/jobs/view/4123456789/?trackingId=xyz&trk=eml"
        )
        == "https://www.linkedin.com/jobs/view/4123456789"
    )
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
from typing import Any, Dict, List

import httpx
import redis
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from app.config import settings


@lru_cache(maxsize=1)
def get_redis_client() -> redis.Redis:
    return redis.Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        password=settings.redis_password,
        decode_responses=True,
    )


@lru_cache(maxsize=1)
def get_qdrant_client() -> QdrantClient:
    return QdrantClient(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key,
    )


def calc_job_md5(job_url: str) -> str:
    normalized = job_url.strip().lower().split("?")[0]
    return hashlib.md5(normalized.encode("utf-8")).hexdigest()


def is_job_seen(job_url: str) -> bool:
    return bool(get_redis_client().exists(f"seen_job:{calc_job_md5(job_url)}"))


def ensure_qdrant_collection(vector_size: int) -> None:
    qdrant = get_qdrant_client()
    existing = [c.name for c in qdrant.get_collections().collections]
    if settings.qdrant_collection not in existing:
        qdrant.create_collection(
            collection_name=settings.qdrant_collection,
            vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
        )


async def get_embedding(client: httpx.AsyncClient, text: str) -> List[float]:
    resp = await client.post(
        f"{settings.ollama_url}/api/embed",
        json={"model": settings.embed_model, "input": text},
        timeout=60.0,
    )
    resp.raise_for_status()
    embeddings = resp.json().get("embeddings") or []
    if not embeddings:
        raise ValueError("Empty embeddings returned from Ollama")
    return embeddings[0]


async def score_job_with_dify(
    client: httpx.AsyncClient, job_title: str, company: str, jd_text: str
) -> Dict[str, Any]:
    payload = {
        "inputs": {
            "job_title": job_title,
            "company": company,
            "jd_text": jd_text,
        },
        "response_mode": "blocking",
        "user": "career-matcher-api",
    }
    headers = {
        "Authorization": f"Bearer {settings.dify_api_key}",
        "Content-Type": "application/json",
    }
    resp = await client.post(
        settings.dify_api_url, json=payload, headers=headers, timeout=120.0
    )
    resp.raise_for_status()
    return resp.json().get("data", {}).get("outputs", {})


def _to_str_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


async def generate_cv_and_intro(
    client: httpx.AsyncClient,
    job_title: str,
    company: str,
    jd_text: str,
    match_score: Any,
    result_json: Any,
) -> Dict[str, Any]:
    prompt = (
        "You are a career application assistant for a Hong Kong candidate.\n"
        "Based ONLY on the provided job info, JD text, and matcher analysis, do NOT invent facts, skills, or numbers.\n"
        "Return a valid JSON object with EXACTLY these five keys:\n"
        "1. 'cv_adjustments' (string): concise bullet points on which existing experience/skills to highlight or reorder.\n"
        "2. 'application_intro' (string): a brief, natural English application introduction (around 100-150 words) tailored to the role. "
        "STRICTLY FORBIDDEN to copy or claim JD responsibilities, tools, or languages not supported by the candidate's CV/matcher analysis; "
        "ONLY use grounded, real achievements from the candidate's profile to address the JD.\n"
        "3. 'missing_skills' (array of strings): check each programming language, framework, tool, domain, and years-of-experience requirement in the JD against the candidate's CV/matcher analysis. "
        "Output each gap as a concise noun phrase (max 8-12 words; do NOT copy full JD sentences), maximum 5 items. Do NOT fabricate; return [] if none.\n"
        "4. 'workload_red_flags' (array of strings): synthesize grounded risk signals from the JD ONLY into concise warnings formatted as '[Risk Type]: brief reason'. "
        "Do NOT copy raw JD sentences verbatim. If no clear red flags exist in the JD, MUST return an empty array [].\n"
        "5. 'interview_probing_questions' (array of strings): 2 concise English questions asked BY THE CANDIDATE TO THE HIRING MANAGER during an interview to uncover hidden workload, team split, on-call expectations, or contract terms. "
        "NEVER write questions from the interviewer's perspective.\n\n"
        f"Job Title: {job_title}\n"
        f"Company: {company}\n"
        f"Match Score: {match_score}\n"
        f"Matcher Analysis: {result_json}\n"
        f"JD:\n{jd_text[:5000]}"
    )
    resp = await client.post(
        f"{settings.ollama_url}/api/chat",
        json={
            "model": settings.chat_model,
            "messages": [{"role": "user", "content": prompt}],
            "format": "json",
            "stream": False,
        },
        timeout=120.0,
    )
    resp.raise_for_status()
    content = resp.json().get("message", {}).get("content", "{}")
    try:
        parsed = json.loads(content)
        raw_cv_adj = parsed.get("cv_adjustments", "")
        if isinstance(raw_cv_adj, list):
            cv_adjustments = "\n".join(
                str(item).strip() for item in raw_cv_adj if str(item).strip()
            )
        else:
            cv_adjustments = str(raw_cv_adj)
        return {
            "cv_adjustments": cv_adjustments,
            "application_intro": str(parsed.get("application_intro", "")),
            "missing_skills": _to_str_list(parsed.get("missing_skills", [])),
            "workload_red_flags": _to_str_list(parsed.get("workload_red_flags", [])),
            "interview_probing_questions": _to_str_list(
                parsed.get("interview_probing_questions", [])
            )[:2],
        }
    except Exception:
        return {
            "cv_adjustments": content,
            "application_intro": "",
            "missing_skills": [],
            "workload_red_flags": [],
            "interview_probing_questions": [],
        }


async def process_single_job(
    job_title: str,
    company: str,
    job_url: str,
    jd_text: str,
    source: str = "manual_or_gmail",
    skip_if_seen: bool = True,
    jd_hydrated: bool = False,
) -> Dict[str, Any]:
    redis_client = get_redis_client()
    qdrant_client = get_qdrant_client()

    job_hash = calc_job_md5(job_url)
    redis_key = f"seen_job:{job_hash}"

    if skip_if_seen and redis_client.exists(redis_key):
        return {
            "job_title": job_title,
            "company": company,
            "job_url": job_url,
            "md5": job_hash,
            "status": "skipped_duplicate",
            "jd_hydrated": jd_hydrated,
        }

    async with httpx.AsyncClient() as client:
        embed_input = f"Title: {job_title}\nCompany: {company}\nJD:\n{jd_text[:6000]}"
        vector = await get_embedding(client, embed_input)
        ensure_qdrant_collection(len(vector))

        dify_outputs = await score_job_with_dify(
            client, job_title, company, jd_text[:8000]
        )
        match_score = dify_outputs.get("match_score", 0)

        try:
            score_num = float(match_score or 0)
        except (TypeError, ValueError):
            score_num = 0.0

        cv_pack: Dict[str, Any] = {
            "cv_adjustments": "",
            "application_intro": "",
            "missing_skills": [],
            "workload_red_flags": [],
            "interview_probing_questions": [],
        }
        if score_num >= settings.min_cv_tailor_score and len(jd_text.strip()) >= 120:
            cv_pack = await generate_cv_and_intro(
                client=client,
                job_title=job_title,
                company=company,
                jd_text=jd_text,
                match_score=score_num,
                result_json=dify_outputs.get("result_json", "{}"),
            )

        if not jd_hydrated and len(jd_text.strip()) < 400:
            cv_pack["workload_red_flags"] = [
                "Full JD not fetched (email snippet only) — open link to inspect workload"
            ]

        point_id = int(job_hash[:15], 16)
        qdrant_payload = {
            "md5": job_hash,
            "source": source,
            "job_title": job_title,
            "company": company,
            "job_url": job_url,
            "jd_text": jd_text,
            "jd_hydrated": jd_hydrated,
            "match_score": match_score,
            "hallucination_warning": dify_outputs.get("hallucination_warning", "true"),
            "unverified_numbers": dify_outputs.get("unverified_numbers", ""),
            "result_json": dify_outputs.get("result_json", "{}"),
            "cv_adjustments": cv_pack["cv_adjustments"],
            "application_intro": cv_pack["application_intro"],
            "missing_skills": cv_pack.get("missing_skills", []),
            "workload_red_flags": cv_pack.get("workload_red_flags", []),
            "interview_probing_questions": cv_pack.get(
                "interview_probing_questions", []
            ),
            "ingested_at": datetime.now(timezone.utc).isoformat(),
        }

        qdrant_client.upsert(
            collection_name=settings.qdrant_collection,
            points=[PointStruct(id=point_id, vector=vector, payload=qdrant_payload)],
        )
        redis_client.set(
            redis_key,
            json.dumps({"title": job_title, "company": company, "score": match_score}),
        )

    return {
        "job_title": job_title,
        "company": company,
        "job_url": job_url,
        "md5": job_hash,
        "status": "ingested",
        "jd_hydrated": jd_hydrated,
        "match_score": match_score,
        "cv_adjustments": cv_pack["cv_adjustments"],
        "application_intro": cv_pack["application_intro"],
        "missing_skills": cv_pack.get("missing_skills", []),
        "workload_red_flags": cv_pack.get("workload_red_flags", []),
        "interview_probing_questions": cv_pack.get("interview_probing_questions", []),
    }
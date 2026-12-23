import os
from dataclasses import dataclass
from typing import Optional

from dotenv import load_dotenv

_env_path = os.getenv("CAREER_MATCHER_ENV_PATH")
if _env_path and os.path.isfile(_env_path):
    load_dotenv(dotenv_path=_env_path)
else:
    load_dotenv()


@dataclass(frozen=True)
class Settings:
    redis_host: str = os.getenv("REDIS_HOST") or "localhost"
    redis_port: int = int(os.getenv("REDIS_PORT") or "6379")
    redis_password: Optional[str] = os.getenv("REDIS_PASSWORD") or None

    qdrant_url: str = os.getenv("QDRANT_URL") or "http://localhost:6333"
    qdrant_api_key: Optional[str] = os.getenv("QDRANT_API_KEY") or None
    qdrant_collection: str = os.getenv("QDRANT_COLLECTION") or "hk_jobs"

    ollama_url: str = os.getenv("OLLAMA_URL") or "http://localhost:11434"
    embed_model: str = os.getenv("EMBED_MODEL") or "bge-m3:latest"
    chat_model: str = os.getenv("CHAT_MODEL") or "qwen2.5:7b"

    dify_api_url: str = os.getenv("DIFY_API_URL") or "http://localhost/v1/workflows/run"
    dify_api_key: str = os.getenv("DIFY_API_KEY") or ""

    min_cv_tailor_score: float = float(os.getenv("MIN_CV_TAILOR_SCORE") or "70")
    job_alert_email: str = os.getenv("JOB_ALERT_EMAIL") or ""


settings = Settings()
from typing import Any, List, Optional

from pydantic import BaseModel, Field


class JobIngestRequest(BaseModel):
    job_title: str = Field(..., min_length=1, description="Title of the job posting")
    company: str = Field(default="Unknown Company", description="Hiring company name")
    job_url: str = Field(..., min_length=1, description="Canonical or alert job URL")
    jd_text: str = Field(..., min_length=1, description="Full JD or alert snippet")
    source: str = Field(default="manual_or_gmail", description="Ingestion source")
    skip_if_seen: bool = Field(default=True, description="Skip if URL hash exists in Redis")


class JobIngestResponse(BaseModel):
    job_title: str
    company: str
    job_url: str
    md5: str
    status: str
    jd_hydrated: bool = False
    match_score: Optional[Any] = None
    cv_adjustments: str = ""
    application_intro: str = ""
    missing_skills: List[str] = Field(default_factory=list)
    workload_red_flags: List[str] = Field(default_factory=list)
    interview_probing_questions: List[str] = Field(default_factory=list)
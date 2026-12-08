"""Modelos de dados do resultado de cada vaga."""
from __future__ import annotations

from pydantic import BaseModel, Field


class JobResult(BaseModel):
    """Resultado de uma vaga."""
    status: str = Field(
        description="applied | skipped | needs_review | failed | no_more_jobs | login_required | dry_run"
    )
    title: str = Field(default="", description="Job title exactly as shown")
    company: str = Field(default="", description="Company name exactly as shown")
    reason: str = Field(default="", description="One short sentence explaining the status")


class ScriptedResult(JobResult):
    """Igual ao JobResult + id da vaga no LinkedIn ."""
    job_id: str = ""

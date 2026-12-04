"""Modelos de dados compartilhados (sem dependência de browser-use)."""
from __future__ import annotations

from pydantic import BaseModel, Field


class JobResult(BaseModel):
    """Resultado de uma vaga. Também é o schema que o agente do browser-use devolve."""
    status: str = Field(
        description="applied | skipped | needs_review | failed | no_more_jobs | login_required | dry_run"
    )
    title: str = Field(default="", description="Job title exactly as shown")
    company: str = Field(default="", description="Company name exactly as shown")
    reason: str = Field(default="", description="One short sentence explaining the status")


class ScriptedResult(JobResult):
    """Igual ao JobResult + id da vaga no LinkedIn (modo scripted)."""
    job_id: str = ""

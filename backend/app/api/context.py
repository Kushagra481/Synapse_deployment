from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.models.repository import Repository
from app.models.memory import ProjectMemory
from app.models.task import Task
from app.models.decision import Decision
from app.models.session import Session
from app.models.memory_fact import ProjectMemoryFact
from app.models.session_artifact import SessionArtifact
from app.services import session_evidence
from app.services.context_pack import build_context_pack
from app.services.memory_facts import active_facts_statement
from app.services.repository_index import search_code

router = APIRouter()


class ContextRequest(BaseModel):
    task: str = Field("", max_length=6000)
    max_tokens: int = Field(4000, ge=128, le=32000)


async def _build(repo_id: str, task: str, max_tokens: int, db: AsyncSession):
    repo = await db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    memory = await db.scalar(select(ProjectMemory).where(ProjectMemory.repository_id == repo_id))
    memory_facts = (
        await db.scalars(
            active_facts_statement(repo_id)
            .order_by(ProjectMemoryFact.verified.desc(), ProjectMemoryFact.confidence.desc())
            .limit(50)
        )
    ).all()
    tasks = (await db.scalars(select(Task).where(Task.repository_id == repo_id).order_by(Task.updated_at.desc()).limit(50))).all()
    decisions = (await db.scalars(select(Decision).where(Decision.repository_id == repo_id).order_by(Decision.updated_at.desc()).limit(50))).all()
    sessions = (await db.scalars(select(Session).where(Session.repository_id == repo_id).order_by(Session.updated_at.desc()).limit(10))).all()
    if sessions:
        artifacts = (
            await db.scalars(
                select(SessionArtifact)
                .where(SessionArtifact.session_id.in_([row.id for row in sessions]))
                .order_by(SessionArtifact.created_at.desc())
            )
        ).all()
        evidence: dict[str, dict] = {}
        for artifact in artifacts:
            entry = evidence.setdefault(artifact.session_id, {})
            if artifact.kind == "diff" and "diff" not in entry:
                line = session_evidence.diff_summary_line(artifact.payload)
                if line:
                    entry["diff"] = line
                    entry["changed_files"] = [f["path"] for f in (artifact.payload.get("files") or [])[:15]]
            elif artifact.kind == "test_run" and "tests" not in entry:
                entry["tests"] = session_evidence.test_summary_line(artifact.payload)
                failed = artifact.payload.get("failed_tests") or []
                if failed:
                    entry["failing_tests"] = failed[:10]
        for row in sessions:
            row.evidence_summary = evidence.get(row.id)
    code_results = []
    retrieval_metadata = {}
    if len(task.strip()) >= 2:
        code_search = await search_code(db, repo_id, task, limit=6)
        code_results = code_search["results"]
        retrieval_metadata = code_search["retrieval"]
    return await build_context_pack(
        repo,
        memory,
        tasks,
        decisions,
        sessions,
        task,
        max_tokens,
        code_results=code_results,
        retrieval_metadata=retrieval_metadata,
        memory_facts=memory_facts,
    )


@router.get("/{repo_id}/context")
async def get_context(repo_id: str, task: str = Query("", max_length=6000), max_tokens: int = Query(4000, ge=128, le=32000), db: AsyncSession = Depends(get_db)):
    return await _build(repo_id, task, max_tokens, db)


@router.post("/{repo_id}/context")
async def create_context(repo_id: str, payload: ContextRequest, db: AsyncSession = Depends(get_db)):
    return await _build(repo_id, payload.task, payload.max_tokens, db)

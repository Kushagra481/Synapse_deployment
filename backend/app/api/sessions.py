from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.models.repository import Repository
from app.models.session import Session, Conversation
from app.models.session import SessionStatus
from app.schemas.session import SessionCreate, SessionUpdate, SessionResponse, ConversationCreate, ConversationUpdate, ConversationResponse
from app.services.session_snapshot import capture_git_snapshot
from app.api.dependencies import require_repository_editor
from app.core.config import settings
from app.models.session_artifact import SessionArtifact
from app.services import session_evidence
from pydantic import BaseModel, Field
from sqlalchemy import delete
from typing import Literal, Optional
import asyncio

router = APIRouter()


@router.post(
    "/{repo_id}/sessions",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_repository_editor)],
)
async def create_session(repo_id: str, payload: SessionCreate, db: AsyncSession = Depends(get_db)):
    repository = await db.get(Repository, repo_id)
    if not repository:
        raise HTTPException(status_code=404, detail="Repository not found")
    snapshot = capture_git_snapshot(repository.local_path)
    session = Session(
        repository_id=repo_id,
        starting_branch=snapshot["branch"],
        starting_commit_sha=snapshot["commit_sha"],
        starting_working_tree_dirty=snapshot["working_tree_dirty"],
        git_snapshot_status=snapshot["status"],
        **payload.model_dump(exclude={"repository_id"}),
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


@router.get("/{repo_id}/sessions")
async def list_sessions(repo_id: str, skip: int = 0, limit: int = 50, db: AsyncSession = Depends(get_db)):
    if not await db.get(Repository, repo_id):
        raise HTTPException(status_code=404, detail="Repository not found")
    limit = min(max(limit, 1), 200)
    total = await db.scalar(select(func.count()).select_from(Session).where(Session.repository_id == repo_id)) or 0
    rows = await db.scalars(select(Session).where(Session.repository_id == repo_id).order_by(Session.updated_at.desc()).offset(max(skip, 0)).limit(limit))
    return {"items": rows.all(), "total": total}


@router.get("/{repo_id}/sessions/{session_id}", response_model=SessionResponse)
async def get_session(repo_id: str, session_id: str, db: AsyncSession = Depends(get_db)):
    row = await db.get(Session, session_id)
    if not row or row.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Session not found")
    return row


@router.patch(
    "/{repo_id}/sessions/{session_id}",
    response_model=SessionResponse,
    dependencies=[Depends(require_repository_editor)],
)
async def update_session(repo_id: str, session_id: str, payload: SessionUpdate, db: AsyncSession = Depends(get_db)):
    row = await db.get(Session, session_id)
    if not row or row.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Session not found")
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(row, key, value)
    if row.status == SessionStatus.COMPLETED:
        repository = await db.get(Repository, repo_id)
        if repository:
            snapshot = capture_git_snapshot(repository.local_path)
            row.handoff_branch = snapshot["branch"]
            row.handoff_commit_sha = snapshot["commit_sha"]
            row.handoff_changed_files = snapshot["changed_files"]
            row.handoff_working_tree_dirty = snapshot["working_tree_dirty"]
            row.git_snapshot_status = snapshot["status"]
            if settings.SESSION_CAPTURE_DIFFS:
                diff = await asyncio.to_thread(
                    session_evidence.capture_diff, repository.local_path, row.starting_commit_sha
                )
                db.add(SessionArtifact(session_id=row.id, repository_id=repo_id, kind="diff", payload=diff))
    await db.commit()
    await db.refresh(row)
    return row


@router.delete(
    "/{repo_id}/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_repository_editor)],
)
async def delete_session(repo_id: str, session_id: str, db: AsyncSession = Depends(get_db)):
    row = await db.get(Session, session_id)
    if not row or row.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Session not found")
    await db.execute(delete(SessionArtifact).where(SessionArtifact.session_id == session_id))
    await db.delete(row)
    await db.commit()
    return None


class TestRunCreate(BaseModel):
    command: Optional[str] = Field(None, max_length=500)
    framework: Optional[str] = Field(None, max_length=64)
    outcome: Optional[Literal["passed", "failed", "error"]] = None
    passed: int = Field(0, ge=0)
    failed: int = Field(0, ge=0)
    errors: int = Field(0, ge=0)
    skipped: int = Field(0, ge=0)
    duration_seconds: Optional[float] = Field(None, ge=0)
    failed_tests: list[str] = Field(default_factory=list, max_length=200)
    output_excerpt: Optional[str] = Field(None, max_length=200000)
    junit_xml: Optional[str] = Field(None, max_length=2_100_000)


def _artifact_dict(row: SessionArtifact) -> dict:
    return {
        "id": row.id,
        "session_id": row.session_id,
        "kind": row.kind,
        "payload": row.payload,
        "summary": (
            session_evidence.diff_summary_line(row.payload)
            if row.kind == "diff"
            else session_evidence.test_summary_line(row.payload)
        ),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def _require_session(db: AsyncSession, repo_id: str, session_id: str) -> Session:
    row = await db.get(Session, session_id)
    if not row or row.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Session not found")
    return row


@router.get("/{repo_id}/sessions/{session_id}/artifacts")
async def list_session_artifacts(
    repo_id: str, session_id: str, include_patch: bool = False, db: AsyncSession = Depends(get_db)
):
    """Diff snapshots and test runs recorded for a session, newest first."""
    await _require_session(db, repo_id, session_id)
    rows = (
        await db.scalars(
            select(SessionArtifact)
            .where(SessionArtifact.session_id == session_id)
            .order_by(SessionArtifact.created_at.desc())
        )
    ).all()
    items = []
    for row in rows:
        item = _artifact_dict(row)
        if row.kind == "diff" and not include_patch:
            item["payload"] = {k: v for k, v in row.payload.items() if k != "patch"}
            item["payload"]["has_patch"] = bool(row.payload.get("patch"))
        items.append(item)
    return {"items": items}


@router.post(
    "/{repo_id}/sessions/{session_id}/diff-snapshots",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_repository_editor)],
)
async def capture_session_diff(repo_id: str, session_id: str, db: AsyncSession = Depends(get_db)):
    """Capture the working-tree diff against the session's starting commit now."""
    row = await _require_session(db, repo_id, session_id)
    repository = await db.get(Repository, repo_id)
    diff = await asyncio.to_thread(session_evidence.capture_diff, repository.local_path, row.starting_commit_sha)
    artifact = SessionArtifact(session_id=session_id, repository_id=repo_id, kind="diff", payload=diff)
    db.add(artifact)
    await db.commit()
    await db.refresh(artifact)
    return _artifact_dict(artifact)


@router.post(
    "/{repo_id}/sessions/{session_id}/test-runs",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_repository_editor)],
)
async def record_test_run(repo_id: str, session_id: str, payload: TestRunCreate, db: AsyncSession = Depends(get_db)):
    """Record a test run the agent executed (counts, excerpt, or a JUnit XML report)."""
    await _require_session(db, repo_id, session_id)
    data = payload.model_dump(exclude={"junit_xml", "output_excerpt"})
    if payload.junit_xml:
        try:
            data.update(session_evidence.parse_junit(payload.junit_xml))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        data["source"] = "junit"
    else:
        data["total"] = payload.passed + payload.failed + payload.errors + payload.skipped
        data["source"] = "reported"
    excerpt, dropped = session_evidence.clean_excerpt(payload.output_excerpt)
    data["output_excerpt"] = excerpt
    data["output_excerpt_dropped_possible_secret"] = dropped
    if not data.get("outcome"):
        data["outcome"] = "failed" if (data.get("failed") or data.get("errors")) else "passed"
    artifact = SessionArtifact(session_id=session_id, repository_id=repo_id, kind="test_run", payload=data)
    db.add(artifact)
    await db.commit()
    await db.refresh(artifact)
    return _artifact_dict(artifact)


@router.post(
    "/{repo_id}/sessions/{session_id}/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_repository_editor)],
)
async def create_conversation(repo_id: str, session_id: str, payload: ConversationCreate, db: AsyncSession = Depends(get_db)):
    session = await db.get(Session, session_id)
    if not session or session.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Session not found")
    conversation = Conversation(repository_id=repo_id, session_id=session_id, **payload.model_dump(exclude={"repository_id", "session_id"}))
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return conversation


@router.get("/{repo_id}/sessions/{session_id}/conversations")
async def list_conversations(repo_id: str, session_id: str, db: AsyncSession = Depends(get_db)):
    session = await db.get(Session, session_id)
    if not session or session.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Session not found")
    rows = await db.scalars(select(Conversation).where(Conversation.session_id == session_id).order_by(Conversation.created_at.desc()))
    items = rows.all()
    return {"items": items, "total": len(items)}


@router.patch(
    "/{repo_id}/sessions/{session_id}/conversations/{conversation_id}",
    response_model=ConversationResponse,
    dependencies=[Depends(require_repository_editor)],
)
async def update_conversation(repo_id: str, session_id: str, conversation_id: str, payload: ConversationUpdate, db: AsyncSession = Depends(get_db)):
    row = await db.get(Conversation, conversation_id)
    if not row or row.repository_id != repo_id or row.session_id != session_id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return row

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import delete, select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Literal

from app.core.database import get_db
from app.models.repository import Repository
from app.schemas.repository import RepositoryCreate, RepositoryListResponse, RepositoryResponse, RepositoryUpdate
from app.schemas.code_index import CodeSearchResponse, IngestionResponse, RepositoryIndexStatus
from app.services.repository_index import (
    RepositoryIndexError,
    get_index_status,
    index_repository,
    search_code,
)
from app.services.graph_index import delete_repository_graph
from app.models.code_index import CodeImport, CodeRelation, CodeSymbol, IndexedFile, RepositoryIndexState
from app.models.evaluation import RetrievalEvalCase, RetrievalEvalRun
from app.models.membership import ProjectMembership
from app.api.dependencies import require_repository_editor, require_repository_owner
from app.models.repository_remote import RepositoryRemote
from app.services import index_jobs, remote_clone
from app.services.architecture import build_architecture_summary, symbol_relations
from app.models.index_job import IndexJob
from app.models.audit import AuditEvent
from app.models.memory_fact import ProjectMemoryFact
from app.models.session import Conversation
from app.models.session_artifact import SessionArtifact
import asyncio
import uuid

router = APIRouter()


@router.post("", response_model=RepositoryResponse, status_code=status.HTTP_201_CREATED)
async def create_repository(
    payload: RepositoryCreate, request: Request, db: AsyncSession = Depends(get_db)
):
    owner_subject = getattr(request.state, "principal", "local")
    if bool(payload.local_path) == bool(payload.remote_url):
        raise HTTPException(status_code=422, detail="Provide either a local path or a remote Git URL.")
    fields = payload.model_dump(exclude={"remote_url", "local_path"})
    if payload.remote_url:
        return await _create_remote_repository(payload, fields, owner_subject, db)
    existing = await db.scalar(
        select(Repository).where(
            Repository.local_path == payload.local_path,
            Repository.owner_subject == owner_subject,
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="A repository with this URL or path already exists")
    repo = Repository(**fields, local_path=payload.local_path, owner_subject=owner_subject)
    return await _save_new_repository(db, repo, owner_subject)


async def _save_new_repository(db: AsyncSession, repo: Repository, owner_subject: str) -> Repository:
    db.add(repo)
    await db.flush()
    db.add(
        ProjectMembership(
            repository_id=repo.id,
            user_subject=owner_subject,
            role="owner",
        )
    )
    await db.commit()
    await db.refresh(repo)
    return repo


async def _create_remote_repository(payload, fields: dict, owner_subject: str, db: AsyncSession):
    if not remote_clone.remote_clone_enabled():
        raise HTTPException(
            status_code=403,
            detail="Remote cloning is disabled on this server. Ask the operator to set REMOTE_CLONE_ENABLED=true.",
        )
    try:
        remote_url = remote_clone.normalize_remote_url(payload.remote_url)
        branch = remote_clone.validate_branch(payload.default_branch)
    except remote_clone.RemoteCloneError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    duplicate = await db.scalar(
        select(Repository.id)
        .join(RepositoryRemote, RepositoryRemote.repository_id == Repository.id)
        .where(Repository.owner_subject == owner_subject, RepositoryRemote.remote_url == remote_url)
    )
    if duplicate:
        raise HTTPException(status_code=409, detail="A repository with this URL or path already exists")
    repo_id = str(uuid.uuid4())
    destination = remote_clone.clone_path_for(repo_id)
    try:
        commit_sha = await asyncio.to_thread(remote_clone.clone, remote_url, destination, branch)
    except remote_clone.RemoteCloneError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    repo = Repository(id=repo_id, **fields, local_path=str(destination), owner_subject=owner_subject)
    repo.remote = RepositoryRemote(
        repository_id=repo_id,
        remote_url=remote_url,
        branch=branch,
        last_fetched_at=remote_clone.now_iso(),
        last_commit_sha=commit_sha,
    )
    try:
        return await _save_new_repository(db, repo, owner_subject)
    except Exception:
        remote_clone.remove_clone(repo_id)
        raise


@router.get("", response_model=RepositoryListResponse)
async def list_repositories(
    request: Request, skip: int = 0, limit: int = 100, db: AsyncSession = Depends(get_db)
):
    limit = min(max(limit, 1), 200)
    owner_subject = getattr(request.state, "principal", "local")
    membership_repositories = select(ProjectMembership.repository_id).where(
        ProjectMembership.user_subject == owner_subject
    )
    owner_filter = or_(
        Repository.owner_subject == owner_subject,
        Repository.id.in_(membership_repositories),
    )
    total = await db.scalar(
        select(__import__("sqlalchemy").func.count())
        .select_from(Repository)
        .where(owner_filter)
    ) or 0
    rows = await db.scalars(
        select(Repository)
        .where(owner_filter)
        .order_by(Repository.updated_at.desc())
        .offset(max(skip, 0))
        .limit(limit)
    )
    return {"items": rows.all(), "total": total}


@router.get("/{repo_id}", response_model=RepositoryResponse)
async def get_repository(repo_id: str, db: AsyncSession = Depends(get_db)):
    repo = await db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    return repo


@router.patch(
    "/{repo_id}",
    response_model=RepositoryResponse,
    dependencies=[Depends(require_repository_editor)],
)
async def update_repository(repo_id: str, payload: RepositoryUpdate, db: AsyncSession = Depends(get_db)):
    repo = await db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(repo, key, value)
    await db.commit()
    await db.refresh(repo)
    return repo


@router.delete(
    "/{repo_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_repository_owner)],
)
async def delete_repository(
    repo_id: str,
    erase_audit: bool = Query(False, description="Also permanently delete this project's audit events."),
    db: AsyncSession = Depends(get_db),
):
    repo = await db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if await index_jobs.active_job(db, repo_id):
        raise HTTPException(status_code=409, detail="Wait for the running indexing job to finish before deleting.")
    graph_result = await delete_repository_graph(repo_id)
    if graph_result in {"failed", "unavailable"}:
        raise HTTPException(
            status_code=503,
            detail="Repository graph could not be verified for deletion; relational records were kept.",
        )
    await db.execute(delete(CodeRelation).where(CodeRelation.repository_id == repo_id))
    await db.execute(delete(CodeImport).where(CodeImport.repository_id == repo_id))
    await db.execute(delete(CodeSymbol).where(CodeSymbol.repository_id == repo_id))
    await db.execute(delete(IndexedFile).where(IndexedFile.repository_id == repo_id))
    await db.execute(delete(RetrievalEvalCase).where(RetrievalEvalCase.repository_id == repo_id))
    await db.execute(delete(RetrievalEvalRun).where(RetrievalEvalRun.repository_id == repo_id))
    await db.execute(
        delete(ProjectMembership).where(ProjectMembership.repository_id == repo_id)
    )
    await db.execute(delete(RepositoryRemote).where(RepositoryRemote.repository_id == repo_id))
    await db.execute(delete(IndexJob).where(IndexJob.repository_id == repo_id))
    # Delete explicitly so erasure does not depend on database FK enforcement.
    await db.execute(delete(SessionArtifact).where(SessionArtifact.repository_id == repo_id))
    await db.execute(delete(Conversation).where(Conversation.repository_id == repo_id))
    await db.execute(delete(ProjectMemoryFact).where(ProjectMemoryFact.repository_id == repo_id))
    if erase_audit:
        await db.execute(delete(AuditEvent).where(AuditEvent.project_id == repo_id))
    index_state = await db.get(RepositoryIndexState, repo_id)
    if index_state:
        await db.delete(index_state)
    await db.delete(repo)
    await db.commit()
    remote_clone.remove_clone(repo_id)
    return None


@router.post("/{repo_id}/fetch", dependencies=[Depends(require_repository_editor)])
async def fetch_remote_repository(repo_id: str, db: AsyncSession = Depends(get_db)):
    """Pull the latest commit for a repository that Synapse cloned. Re-index afterwards."""
    repo = await db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    remote = await db.get(RepositoryRemote, repo_id)
    if not remote:
        raise HTTPException(status_code=409, detail="This repository was registered from a local path and has no remote to fetch.")
    if not remote_clone.remote_clone_enabled():
        raise HTTPException(status_code=403, detail="Remote cloning is disabled on this server.")
    try:
        commit_sha = await asyncio.to_thread(
            remote_clone.fetch, remote.remote_url, remote_clone.clone_path_for(repo_id), remote.branch
        )
    except remote_clone.RemoteCloneError as exc:
        remote.last_error = str(exc)
        await db.commit()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    fetched_at = remote_clone.now_iso()
    remote_url = remote.remote_url
    remote.last_error = None
    remote.last_commit_sha = commit_sha
    remote.last_fetched_at = fetched_at
    await db.commit()
    return {
        "repository_id": repo_id,
        "remote_url": remote_url,
        "commit_sha": commit_sha,
        "fetched_at": fetched_at,
    }


@router.post(
    "/{repo_id}/ingest",
    response_model=IngestionResponse,
    dependencies=[Depends(require_repository_editor)],
)
async def ingest_repository(
    repo_id: str,
    full_reindex: bool = Query(False, description="Re-parse every eligible file, even when its hash is unchanged."),
    db: AsyncSession = Depends(get_db),
):
    repository = await db.get(Repository, repo_id)
    if not repository:
        raise HTTPException(status_code=404, detail="Repository not found")
    try:
        result = await index_repository(db, repository, force=full_reindex)
    except RepositoryIndexError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ingestion_status": "completed", **result}


@router.post(
    "/{repo_id}/index-jobs",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_repository_editor)],
)
async def start_index_job(
    repo_id: str,
    request: Request,
    full_reindex: bool = Query(False, description="Re-parse every eligible file."),
    pull: bool = Query(False, description="Fetch the latest remote commit first (cloned repositories only)."),
    db: AsyncSession = Depends(get_db),
):
    """Start indexing in the background; poll GET /index-jobs/{job_id} for progress."""
    repository = await db.get(Repository, repo_id)
    if not repository:
        raise HTTPException(status_code=404, detail="Repository not found")
    if pull and not await db.get(RepositoryRemote, repo_id):
        raise HTTPException(status_code=409, detail="This repository has no remote to pull from.")
    try:
        job = await index_jobs.enqueue(
            db,
            repo_id,
            full_reindex=full_reindex,
            pull_remote=pull,
            requested_by=getattr(request.state, "principal", None),
        )
    except index_jobs.JobConflict as conflict:
        raise HTTPException(
            status_code=409,
            detail={"message": str(conflict), "job": index_jobs.job_to_dict(conflict.job)},
        ) from None
    return index_jobs.job_to_dict(job)


@router.get("/{repo_id}/index-jobs")
async def list_index_jobs(
    repo_id: str, limit: int = Query(10, ge=1, le=50), db: AsyncSession = Depends(get_db)
):
    rows = await db.scalars(
        select(IndexJob)
        .where(IndexJob.repository_id == repo_id)
        .order_by(IndexJob.created_at.desc())
        .limit(limit)
    )
    return {"items": [index_jobs.job_to_dict(job) for job in rows.all()]}


@router.get("/{repo_id}/index-jobs/{job_id}")
async def get_index_job(repo_id: str, job_id: str, db: AsyncSession = Depends(get_db)):
    job = await db.get(IndexJob, job_id)
    if not job or job.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Indexing job not found")
    return index_jobs.job_to_dict(job)


@router.get("/{repo_id}/index", response_model=RepositoryIndexStatus)
async def repository_index_status(repo_id: str, db: AsyncSession = Depends(get_db)):
    repository = await db.get(Repository, repo_id)
    if not repository:
        raise HTTPException(status_code=404, detail="Repository not found")
    state = await get_index_status(db, repo_id)
    return {
        "repository_id": repo_id,
        "ingestion_status": repository.ingestion_status.value,
        "ingestion_error": repository.ingestion_error,
        **(state or {}),
    }


@router.get("/{repo_id}/code/search", response_model=CodeSearchResponse)
async def search_repository_code(
    repo_id: str,
    q: str = Query(..., min_length=2, max_length=300),
    path: str | None = Query(None, max_length=1024),
    limit: int = Query(20, ge=1, le=50),
    profile: Literal["lexical", "hybrid", "jev"] = Query("hybrid"),
    db: AsyncSession = Depends(get_db),
):
    if not await db.get(Repository, repo_id):
        raise HTTPException(status_code=404, detail="Repository not found")
    return await search_code(
        db, repo_id, q, limit=limit, path_filter=path, ranking_profile=profile
    )

@router.get("/{repo_id}/architecture")
async def repository_architecture(repo_id: str, db: AsyncSession = Depends(get_db)):
    """Source-cited architecture summary derived statically from the code index."""
    repository = await db.get(Repository, repo_id)
    if not repository:
        raise HTTPException(status_code=404, detail="Repository not found")
    return await build_architecture_summary(db, repo_id, repository.name)


@router.get("/{repo_id}/code/relations")
async def code_relations(
    repo_id: str,
    symbol_id: str | None = Query(None, max_length=36),
    path: str | None = Query(None, max_length=1024, description="File path, used with name"),
    name: str | None = Query(None, max_length=1024, description="Qualified symbol name, e.g. Service.run"),
    direction: Literal["in", "out", "both"] = Query("both"),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Callers, callees and base types of one symbol (static, best-effort)."""
    if not await db.get(Repository, repo_id):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not symbol_id:
        if not name:
            raise HTTPException(status_code=422, detail="Provide symbol_id, or name (optionally with path).")
        statement = select(CodeSymbol).where(
            CodeSymbol.repository_id == repo_id, CodeSymbol.qualified_name == name
        )
        if path:
            statement = statement.join(IndexedFile, IndexedFile.id == CodeSymbol.file_id).where(
                IndexedFile.relative_path == path
            )
        matches = (await db.scalars(statement.limit(2))).all()
        if not matches:
            raise HTTPException(status_code=404, detail="Symbol not found in the index")
        if len(matches) > 1:
            raise HTTPException(status_code=409, detail="Several symbols share that name; add path to disambiguate.")
        symbol_id = matches[0].id
    result = await symbol_relations(db, repo_id, symbol_id, direction=direction, limit=limit)
    if not result:
        raise HTTPException(status_code=404, detail="Symbol not found in the index")
    return result

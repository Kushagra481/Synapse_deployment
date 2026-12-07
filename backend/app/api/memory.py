from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.models.memory import ProjectMemory, Bug
from app.models.repository import Repository
from app.schemas.memory import ProjectMemoryCreate, ProjectMemoryResponse, ProjectMemoryUpdate, BugCreate, BugUpdate, BugResponse
from app.models.memory_fact import ProjectMemoryFact
from app.schemas.memory_fact import MemoryFactCreate, MemoryFactCreateResponse, MemoryFactResponse
from app.services.memory_facts import FactError, create_fact, soft_delete_fact

router = APIRouter()
from app.api.dependencies import require_repository_editor, require_repository_owner
from app.services.retention import erase_facts


async def _repo(db: AsyncSession, repo_id: str):
    if not await db.get(Repository, repo_id):
        raise HTTPException(status_code=404, detail="Repository not found")


@router.get("/{repo_id}/memory", response_model=ProjectMemoryResponse)
async def get_memory(repo_id: str, db: AsyncSession = Depends(get_db)):
    await _repo(db, repo_id)
    memory = await db.scalar(select(ProjectMemory).where(ProjectMemory.repository_id == repo_id))
    if not memory:
        return ProjectMemoryResponse(repository_id=repo_id)
    return memory


@router.post(
    "/{repo_id}/memory",
    response_model=ProjectMemoryResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_repository_editor)],
)
async def upsert_memory(repo_id: str, payload: ProjectMemoryCreate, db: AsyncSession = Depends(get_db)):
    await _repo(db, repo_id)
    memory = await db.scalar(select(ProjectMemory).where(ProjectMemory.repository_id == repo_id))
    values = payload.model_dump(exclude={"repository_id"}, exclude_unset=True)
    if memory is None:
        memory = ProjectMemory(repository_id=repo_id, **values)
        db.add(memory)
    else:
        for key, value in values.items():
            setattr(memory, key, value)
    await db.commit()
    await db.refresh(memory)
    return memory


@router.patch(
    "/{repo_id}/memory",
    response_model=ProjectMemoryResponse,
    dependencies=[Depends(require_repository_editor)],
)
async def update_memory(repo_id: str, payload: ProjectMemoryUpdate, db: AsyncSession = Depends(get_db)):
    await _repo(db, repo_id)
    memory = await db.scalar(select(ProjectMemory).where(ProjectMemory.repository_id == repo_id))
    if memory is None:
        memory = ProjectMemory(repository_id=repo_id)
        db.add(memory)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(memory, key, value)
    await db.commit()
    await db.refresh(memory)
    return memory


@router.get("/{repo_id}/bugs")
async def list_bugs(repo_id: str, skip: int = 0, limit: int = 100, db: AsyncSession = Depends(get_db)):
    await _repo(db, repo_id)
    limit = min(max(limit, 1), 200)
    total = await db.scalar(select(func.count()).select_from(Bug).where(Bug.repository_id == repo_id)) or 0
    rows = await db.scalars(select(Bug).where(Bug.repository_id == repo_id).order_by(Bug.updated_at.desc()).offset(max(skip, 0)).limit(limit))
    return {"items": rows.all(), "total": total}


@router.post(
    "/{repo_id}/bugs",
    response_model=BugResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_repository_editor)],
)
async def create_bug(repo_id: str, payload: BugCreate, db: AsyncSession = Depends(get_db)):
    await _repo(db, repo_id)
    bug = Bug(repository_id=repo_id, **payload.model_dump(exclude={"repository_id"}))
    db.add(bug)
    await db.commit()
    await db.refresh(bug)
    return bug


@router.patch(
    "/{repo_id}/bugs/{bug_id}",
    response_model=BugResponse,
    dependencies=[Depends(require_repository_editor)],
)
async def update_bug(repo_id: str, bug_id: str, payload: BugUpdate, db: AsyncSession = Depends(get_db)):
    bug = await db.get(Bug, bug_id)
    if not bug or bug.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Bug not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(bug, key, value)
    await db.commit()
    await db.refresh(bug)
    return bug


@router.delete(
    "/{repo_id}/bugs/{bug_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_repository_editor)],
)
async def delete_bug(repo_id: str, bug_id: str, db: AsyncSession = Depends(get_db)):
    bug = await db.get(Bug, bug_id)
    if not bug or bug.repository_id != repo_id:
        raise HTTPException(status_code=404, detail="Bug not found")
    await db.delete(bug)
    await db.commit()
    return None


@router.get("/{repo_id}/memory/facts", response_model=list[MemoryFactResponse])
async def list_memory_facts(
    repo_id: str,
    q: str | None = Query(None, max_length=300),
    fact_type: str | None = Query(None, max_length=64),
    source_type: str | None = Query(None, max_length=32),
    min_confidence: float = Query(0.0, ge=0.0, le=1.0),
    include_stale: bool = False,
    db: AsyncSession = Depends(get_db),
):
    await _repo(db, repo_id)
    statement = select(ProjectMemoryFact).where(
        ProjectMemoryFact.repository_id == repo_id,
        ProjectMemoryFact.deleted_at.is_(None),
        ProjectMemoryFact.confidence >= min_confidence,
    )
    if not include_stale:
        statement = statement.where(
            ProjectMemoryFact.is_stale.is_(False),
            ProjectMemoryFact.conflict_status == "clear",
            ProjectMemoryFact.superseded_by_id.is_(None),
        )
    if fact_type:
        statement = statement.where(ProjectMemoryFact.fact_type == fact_type)
    if source_type:
        statement = statement.where(ProjectMemoryFact.source_type == source_type)
    if q:
        pattern = f"%{q}%"
        statement = statement.where(
            or_(
                ProjectMemoryFact.title.ilike(pattern),
                ProjectMemoryFact.content.ilike(pattern),
                ProjectMemoryFact.topic_key.ilike(pattern),
            )
        )
    rows = await db.scalars(statement.order_by(ProjectMemoryFact.updated_at.desc()).limit(200))
    return rows.all()


@router.post(
    "/{repo_id}/memory/facts",
    response_model=MemoryFactCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_repository_editor)],
)
async def create_memory_fact(
    repo_id: str, payload: MemoryFactCreate, db: AsyncSession = Depends(get_db)
):
    await _repo(db, repo_id)
    try:
        fact, conflict_ids = await create_fact(db, repo_id, payload)
    except FactError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail) from None
    await db.commit()
    await db.refresh(fact)
    return {"fact": fact, "conflicts": conflict_ids}


@router.delete(
    "/{repo_id}/memory/facts/{fact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_repository_editor)],
)
async def soft_delete_memory_fact(
    repo_id: str, fact_id: str, db: AsyncSession = Depends(get_db)
):
    if not await soft_delete_fact(db, repo_id, fact_id):
        raise HTTPException(status_code=404, detail="Memory fact not found")
    await db.commit()
    return None


class FactErasureRequest(BaseModel):
    # None erases every soft-deleted fact in the project.
    fact_ids: list[str] | None = Field(default=None, max_length=1000)


@router.post(
    "/{repo_id}/memory/facts/erase",
    dependencies=[Depends(require_repository_owner)],
)
async def erase_memory_facts(
    repo_id: str, payload: FactErasureRequest, db: AsyncSession = Depends(get_db)
):
    """Permanently delete memory facts. This cannot be undone."""
    erased = await erase_facts(db, repo_id, payload.fact_ids)
    await db.commit()
    return {"erased": erased}

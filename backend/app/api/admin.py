"""Workspace administration: accounts, password-reset codes and invitations."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_bearer_auth
from app.core.auth import configured_users
from app.core.config import is_test_runtime, settings
from app.core.database import get_db
from app.models.account_lifecycle import Invitation
from app.models.user_account import UserAccount
from app.models.membership import ProjectMembership
from app.models.account_lifecycle import PasswordReset
from app.models.repository import Repository
from app.services import account_admin, retention
from app.services.local_accounts import normalize_username

router = APIRouter(prefix="/admin", tags=["Administration"])


async def require_admin(principal: str = Depends(require_bearer_auth)) -> str:
    if not settings.AUTH_ENABLED or is_test_runtime():
        # Single-operator local mode: there is nobody else to administer.
        return principal
    if not account_admin.is_admin(principal):
        raise HTTPException(status_code=403, detail="Workspace admin access required.")
    return principal


class RetentionRun(BaseModel):
    dry_run: bool = True
    # One-off windows in days, by policy key; omitted keys use the configured window.
    overrides: dict[str, int] = Field(default_factory=dict)


class InvitationCreate(BaseModel):
    expires_in_hours: int = Field(default=72, ge=1, le=account_admin.MAX_INVITATION_HOURS)
    max_uses: int = Field(default=1, ge=1, le=account_admin.MAX_INVITATION_USES)
    note: str | None = Field(default=None, max_length=255)


async def _account_or_404(db: AsyncSession, username: str) -> UserAccount:
    account = await db.scalar(
        select(UserAccount).where(UserAccount.username == normalize_username(username))
    )
    if account is None:
        if username in configured_users():
            raise HTTPException(
                status_code=409,
                detail="This account is configured by the server environment and is managed there.",
            )
        raise HTTPException(status_code=404, detail="Account not found.")
    return account


@router.get("/accounts")
async def list_accounts(_: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(UserAccount).order_by(UserAccount.username))).all()
    accounts = [
        {
            "username": name,
            "source": "environment",
            "is_active": True,
            "is_admin": account_admin.is_admin(name),
            "created_at": None,
        }
        for name in sorted(configured_users())
    ]
    accounts += [
        {
            "username": row.username,
            "source": "signup",
            "is_active": row.is_active,
            "is_admin": account_admin.is_admin(row.username),
            "created_at": account_admin.as_aware(row.created_at).isoformat() if row.created_at else None,
        }
        for row in rows
    ]
    return {"accounts": accounts}


@router.post("/accounts/{username}/deactivate")
async def deactivate_account(
    username: str, principal: str = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    account = await _account_or_404(db, username)
    name = account.username
    if name == principal:
        raise HTTPException(status_code=409, detail="You cannot deactivate your own account.")
    account.is_active = False
    await account_admin.revoke_tokens(db, name)
    await db.commit()
    return {"username": name, "is_active": False}


@router.post("/accounts/{username}/activate")
async def activate_account(
    username: str, _: str = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    account = await _account_or_404(db, username)
    name = account.username
    account.is_active = True
    await db.commit()
    return {"username": name, "is_active": True}


@router.post("/accounts/{username}/reset-code", status_code=201)
async def create_reset_code(
    username: str, principal: str = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    account = await _account_or_404(db, username)
    if not account.is_active:
        raise HTTPException(status_code=409, detail="Reactivate the account before resetting its password.")
    name = account.username
    code, expires_at = await account_admin.create_reset(db, name, principal)
    await db.commit()
    return {
        "username": name,
        "code": code,
        "expires_at": expires_at.isoformat(),
        "note": "Shown once. Give it to the account owner; they enter it on the sign-in page.",
    }


@router.get("/invitations")
async def list_invitations(_: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.scalars(select(Invitation).order_by(Invitation.created_at.desc()).limit(200))
    ).all()
    return {"invitations": [account_admin.invitation_to_dict(row) for row in rows]}


@router.post("/invitations", status_code=201)
async def create_invitation(
    payload: InvitationCreate,
    principal: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not settings.AUTH_ENABLED or is_test_runtime():
        raise HTTPException(status_code=409, detail="Authentication is disabled.")
    code = account_admin.new_code()
    invitation = Invitation(
        code_hash=account_admin.hash_code(code),
        created_by=principal,
        note=(payload.note or "").strip() or None,
        max_uses=payload.max_uses,
        use_count=0,
        expires_at=account_admin.now_utc() + timedelta(hours=payload.expires_in_hours),
    )
    db.add(invitation)
    await db.commit()
    await db.refresh(invitation)
    return {**account_admin.invitation_to_dict(invitation), "code": code}


@router.delete("/invitations/{invitation_id}")
async def revoke_invitation(
    invitation_id: str, _: str = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    invitation = await db.get(Invitation, invitation_id)
    if invitation is None:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    if invitation.revoked_at is None:
        invitation.revoked_at = account_admin.now_utc()
        await db.commit()
        await db.refresh(invitation)
    return account_admin.invitation_to_dict(invitation)


@router.delete("/accounts/{username}")
async def erase_account(
    username: str, principal: str = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    """Permanently erase a deactivated signed-up account.

    Removes the account, its project memberships and reset codes, and replaces
    its name in the audit trail with a stable pseudonym. Accounts that still own
    repositories are refused: delete those repositories first. Tokens stay
    revoked so a later account with the same name cannot reuse them.
    """
    account = await _account_or_404(db, username)
    name = account.username
    if name == principal:
        raise HTTPException(status_code=409, detail="You cannot erase your own account.")
    if account.is_active:
        raise HTTPException(status_code=409, detail="Deactivate the account before erasing it.")
    owned = int(
        await db.scalar(
            select(func.count()).select_from(Repository).where(Repository.owner_subject == name)
        )
        or 0
    )
    if owned:
        raise HTTPException(
            status_code=409,
            detail=f"This account still owns {owned} repositor{'y' if owned == 1 else 'ies'}. Delete them first.",
        )
    memberships = (
        await db.execute(delete(ProjectMembership).where(ProjectMembership.user_subject == name))
    ).rowcount or 0
    await db.execute(delete(PasswordReset).where(PasswordReset.username == name))
    await db.execute(
        update(Invitation).where(Invitation.last_used_by == name).values(last_used_by=None)
    )
    audit_rows = await retention.pseudonymize_audit_actor(db, name)
    await account_admin.revoke_tokens(db, name)
    await db.delete(account)
    await db.commit()
    return {
        "username": name,
        "erased": True,
        "memberships_removed": int(memberships),
        "audit_events_pseudonymized": audit_rows,
        "audit_pseudonym": retention.pseudonym(name),
    }


@router.get("/retention")
async def retention_status(_: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    preview = await retention.run_retention(db, dry_run=True)
    return {
        "automatic": retention.automatic_retention_enabled(),
        "interval_hours": settings.RETENTION_INTERVAL_HOURS,
        "policies": retention.describe_policies(),
        "preview": preview["results"],
    }


@router.post("/retention/run")
async def run_retention_now(
    payload: RetentionRun, _: str = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    unknown = set(payload.overrides) - retention.POLICY_KEYS
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown policies: {', '.join(sorted(unknown))}")
    if any(days < 1 for days in payload.overrides.values()):
        raise HTTPException(status_code=422, detail="Override windows must be at least 1 day.")
    return await retention.run_retention(db, overrides=payload.overrides, dry_run=payload.dry_run)

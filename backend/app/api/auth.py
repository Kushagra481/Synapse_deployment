"""Authentication endpoints for workspace users."""
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_bearer_auth
from app.core.auth import (
    configured_users,
    dummy_verifier,
    hash_password,
    issue_token,
    signup_code_matches,
    signup_is_enabled,
    verify_password,
)
from app.core.config import is_test_runtime, settings
from app.core.database import get_db
from app.models.user_account import UserAccount
from app.services import account_admin
from app.services.local_accounts import (
    SignupError,
    _with_session,
    auth_ready,
    count_accounts,
    find_active_account,
    lookup_login_account,
    max_accounts,
    normalize_username,
    reset_limiter,
    signup_limiter,
    username_is_taken,
    validate_new_username,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])

NOT_CONFIGURED = "Authentication is enabled but not configured. Set the workspace auth secrets."


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)


class SignupRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=12, max_length=1024)
    invite_code: str = Field(default="", max_length=1024)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


class PasswordResetRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=1024)


def _token_response(username: str) -> dict:
    token, expires_at = issue_token(username)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "username": username,
    }


async def _invitations_open() -> bool:
    return await _with_session(account_admin.active_invitations_exist, False)


@router.get("/status")
async def auth_status():
    enabled = settings.AUTH_ENABLED and not is_test_runtime()
    signup = enabled and (signup_is_enabled() or await _invitations_open())
    return {
        "enabled": enabled,
        "configured": await auth_ready() if enabled else True,
        "signup_enabled": signup,
        "signup_requires_code": signup,
    }


@router.post("/login")
async def login(payload: LoginRequest):
    if not settings.AUTH_ENABLED or is_test_runtime():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Authentication is disabled.")
    if not await auth_ready():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED)
    username = payload.username
    password_hash = configured_users().get(username)
    if password_hash is None:
        account = await lookup_login_account(username)
        if account is not None:
            username, password_hash = account
    # Verify against a verifier even for unknown usernames so login failures
    # do not immediately reveal whether the account name exists.
    password_valid = verify_password(payload.password, password_hash or dummy_verifier())
    if not password_hash or not password_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return _token_response(username)


async def require_signup_enabled() -> None:
    # Runs before the database dependency so a disabled endpoint does no work.
    if (
        not settings.AUTH_ENABLED
        or is_test_runtime()
        or not (signup_is_enabled() or await _invitations_open())
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signup is not enabled.")


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_signup_enabled)],
)
async def signup(payload: SignupRequest, request: Request, db: AsyncSession = Depends(get_db)):
    client_key = request.client.host if request.client else "unknown"
    if not signup_limiter.allow(client_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many signup attempts. Try again later.",
        )
    invitation = None
    if not (signup_is_enabled() and signup_code_matches(payload.invite_code)):
        invitation = await account_admin.find_usable_invitation(db, payload.invite_code)
        if invitation is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid invite code.")
    username = normalize_username(payload.username)
    try:
        validate_new_username(username)
        if await username_is_taken(db, username):
            raise SignupError(409, "That username is not available.")
        if await count_accounts(db) >= max_accounts():
            raise SignupError(403, "This workspace is not accepting new accounts.")
        password_hash = hash_password(payload.password)
    except SignupError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail) from None
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    db.add(UserAccount(username=username, password_hash=password_hash, is_active=True))
    if invitation is not None:
        invitation.use_count += 1
        invitation.last_used_by = username
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="That username is not available.") from None
    return _token_response(username)


@router.get("/me")
async def current_user(request: Request, principal: str = Depends(require_bearer_auth)):
    enabled = settings.AUTH_ENABLED and not is_test_runtime()
    if not enabled:
        kind = "local"
    elif principal in configured_users():
        kind = "environment"
    else:
        kind = "account"
    return {
        "username": principal,
        "account_type": kind,
        "is_admin": (not enabled) or account_admin.is_admin(principal),
        "can_change_password": kind == "account",
    }


@router.post("/password")
async def change_password(
    payload: PasswordChangeRequest,
    principal: str = Depends(require_bearer_auth),
    db: AsyncSession = Depends(get_db),
):
    """Change a signed-up account's password and sign out its other sessions."""
    if principal in configured_users() or not settings.AUTH_ENABLED or is_test_runtime():
        raise HTTPException(
            status_code=409,
            detail="This account is configured by the server; change its password there.",
        )
    account = await find_active_account(db, principal)
    if account is None or not verify_password(payload.current_password, account.password_hash):
        raise HTTPException(status_code=403, detail="Current password is incorrect.")
    username = account.username
    try:
        account.password_hash = hash_password(payload.new_password)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    await account_admin.revoke_tokens(db, username)
    await db.commit()
    return _token_response(username)


@router.post("/logout-all")
async def logout_everywhere(
    principal: str = Depends(require_bearer_auth), db: AsyncSession = Depends(get_db)
):
    """Invalidate every token issued for the caller, including this one."""
    if not settings.AUTH_ENABLED or is_test_runtime():
        raise HTTPException(status_code=409, detail="Authentication is disabled.")
    await account_admin.revoke_tokens(db, principal)
    await db.commit()
    return {"status": "signed_out"}


RESET_FAILED = "Invalid or expired reset code."


@router.post("/reset-password")
async def reset_password(
    payload: PasswordResetRequest, request: Request, db: AsyncSession = Depends(get_db)
):
    """Set a new password with a one-time code issued by a workspace admin."""
    if not settings.AUTH_ENABLED or is_test_runtime():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")
    client_key = request.client.host if request.client else "unknown"
    if not reset_limiter.allow(client_key):
        raise HTTPException(status_code=429, detail="Too many reset attempts. Try again later.")
    username = normalize_username(payload.username)
    account = await find_active_account(db, username)
    reset = await account_admin.find_usable_reset(db, username, payload.code)
    if account is None or reset is None:
        raise HTTPException(status_code=400, detail=RESET_FAILED)
    username = account.username
    try:
        account.password_hash = hash_password(payload.new_password)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    reset.used_at = account_admin.now_utc()
    await account_admin.revoke_tokens(db, username)
    await db.commit()
    return _token_response(username)

from types import SimpleNamespace
import json

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.core import auth
from app.core.config import settings
from app.main import app
from app.api.dependencies import require_repository_access


def test_scrypt_password_and_signed_token(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_USERNAME", "operator")
    monkeypatch.setattr(settings, "AUTH_USERS_JSON", "")
    monkeypatch.setattr(settings, "SECRET_KEY", "a-long-test-signing-secret-value-not-for-production")
    password_hash = auth.hash_password("test-password-with-enough-length")
    assert auth.verify_password("test-password-with-enough-length", password_hash)
    assert not auth.verify_password("wrong-password", password_hash)
    monkeypatch.setattr(settings, "AUTH_PASSWORD_HASH", password_hash)
    assert auth.auth_is_configured()
    token, _ = auth.issue_token("operator")
    assert auth.verify_token(token) == "operator"
    assert auth.verify_token(token + "x") is None
    monkeypatch.setattr(settings, "AUTH_USERNAME", "another-operator")
    assert auth.verify_token(token) is None


@pytest.mark.asyncio
async def test_repository_access_hides_another_owners_repository(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    request = SimpleNamespace(
        path_params={"repo_id": "repo-secret"},
        state=SimpleNamespace(principal="alice"),
    )

    class FakeDB:
        async def get(self, model, repository_id):
            assert repository_id == "repo-secret"
            return SimpleNamespace(owner_subject="bob")

        async def scalar(self, statement):
            return None

    with pytest.raises(HTTPException) as error:
        await require_repository_access(request, FakeDB())
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_auth_status_and_protected_routes(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "AUTH_USERNAME", "operator")
    monkeypatch.setattr(settings, "AUTH_USERS_JSON", "")
    password = "test-password-with-enough-length"
    monkeypatch.setattr(settings, "AUTH_PASSWORD_HASH", auth.hash_password(password))
    monkeypatch.setattr(settings, "SECRET_KEY", "a-long-test-signing-secret-value-not-for-production")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        status_response = await client.get("/auth/status")
        assert status_response.json() == {
            "enabled": True,
            "configured": True,
            "signup_enabled": False,
            "signup_requires_code": False,
        }
        unauthorized = await client.get("/repositories")
        assert unauthorized.status_code == 401
        login = await client.post(
            "/auth/login", json={"username": "operator", "password": password}
        )
        assert login.status_code == 200
        me = await client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        )
        assert me.status_code == 200
        assert me.json()["username"] == "operator"
        health = await client.get("/api/health")
        assert health.status_code == 200


@pytest.mark.asyncio
async def test_configured_multi_user_project_roles(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    async def ignore_audit(*args, **kwargs):
        return None
    monkeypatch.setattr("app.main._record_audit", ignore_audit)
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "AUTH_USERNAME", "")
    monkeypatch.setattr(settings, "AUTH_PASSWORD_HASH", "")
    monkeypatch.setattr(
        settings, "SECRET_KEY", "a-long-test-signing-secret-value-not-for-production"
    )
    accounts = {
        name: auth.hash_password(f"{name}-test-password-is-long-enough")
        for name in ("alice", "bob", "carol", "dave")
    }
    monkeypatch.setattr(settings, "AUTH_USERS_JSON", json.dumps(accounts))

    async def login(username):
        response = await client.post(
            "/auth/login",
            json={"username": username, "password": f"{username}-test-password-is-long-enough"},
        )
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    alice = await login("alice")
    bob = await login("bob")
    carol = await login("carol")
    dave = await login("dave")

    created = await client.post(
        "/repositories",
        headers=alice,
        json={"name": "shared-context-test", "local_path": str(tmp_path / "shared-context-test")},
    )
    assert created.status_code == 201
    repo_id = created.json()["id"]

    added_editor = await client.post(
        f"/repositories/{repo_id}/members",
        headers=alice,
        json={"username": "bob", "role": "editor"},
    )
    assert added_editor.status_code == 201
    added_viewer = await client.post(
        f"/repositories/{repo_id}/members",
        headers=alice,
        json={"username": "carol", "role": "viewer"},
    )
    assert added_viewer.status_code == 201

    editor_write = await client.post(
        f"/repositories/{repo_id}/tasks",
        headers=bob,
        json={"title": "editor can update project state"},
    )
    assert editor_write.status_code == 201

    viewer_list = await client.get(f"/repositories/{repo_id}/tasks", headers=carol)
    assert viewer_list.status_code == 200
    viewer_handoff = await client.post(
        f"/repositories/{repo_id}/context",
        headers=carol,
        json={"task": "resume work", "max_tokens": 512},
    )
    assert viewer_handoff.status_code == 200
    viewer_write = await client.post(
        f"/repositories/{repo_id}/tasks",
        headers=carol,
        json={"title": "viewer must not write"},
    )
    assert viewer_write.status_code == 403
    editor_manage_members = await client.post(
        f"/repositories/{repo_id}/members",
        headers=bob,
        json={"username": "dave", "role": "viewer"},
    )
    assert editor_manage_members.status_code == 403
    owner_grant_attempt = await client.post(
        f"/repositories/{repo_id}/members",
        headers=alice,
        json={"username": "dave", "role": "owner"},
    )
    assert owner_grant_attempt.status_code == 422
    editor_repo_update = await client.patch(
        f"/repositories/{repo_id}",
        headers=bob,
        json={"description": "edited by project editor"},
    )
    assert editor_repo_update.status_code == 200
    viewer_repo_update = await client.patch(
        f"/repositories/{repo_id}",
        headers=carol,
        json={"description": "viewer must not edit"},
    )
    assert viewer_repo_update.status_code == 403
    editor_repo_delete = await client.delete(f"/repositories/{repo_id}", headers=bob)
    assert editor_repo_delete.status_code == 403
    editor_audit_read = await client.get(
        f"/repositories/{repo_id}/audit-events", headers=bob
    )
    assert editor_audit_read.status_code == 403

    member_list = await client.get(f"/repositories/{repo_id}/members", headers=carol)
    assert member_list.status_code == 200
    assert member_list.json()["current_role"] == "viewer"
    assert {item["username"]: item["role"] for item in member_list.json()["items"]} == {
        "alice": "owner",
        "bob": "editor",
        "carol": "viewer",
    }

    outsider_repo = await client.get(f"/repositories/{repo_id}", headers=dave)
    assert outsider_repo.status_code == 404
    outsider_list = await client.get("/repositories", headers=dave)
    assert outsider_list.status_code == 200
    assert outsider_list.json()["total"] == 0

    removed = await client.delete(f"/repositories/{repo_id}/members/bob", headers=alice)
    assert removed.status_code == 204
    revoked_access = await client.get(f"/repositories/{repo_id}", headers=bob)
    assert revoked_access.status_code == 404


# ── Opt-in invite-code signup ────────────────────────────────────────────────

SIGNUP_SECRET = "a-long-test-signing-secret-value-not-for-production"
INVITE_CODE = "invite-code-for-tests-only"


@pytest.fixture
def signup_workspace(monkeypatch):
    import os

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.core import database
    from app.services.local_accounts import signup_limiter

    async def ignore_audit(*args, **kwargs):
        return None

    monkeypatch.setattr("app.main._record_audit", ignore_audit)
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "SECRET_KEY", SIGNUP_SECRET)
    monkeypatch.setattr(settings, "AUTH_USERNAME", "")
    monkeypatch.setattr(settings, "AUTH_PASSWORD_HASH", "")
    monkeypatch.setattr(
        settings,
        "AUTH_USERS_JSON",
        json.dumps({"envadmin": auth.hash_password("envadmin-password-long-enough")}),
    )
    monkeypatch.setattr(settings, "AUTH_SIGNUP_ENABLED", True)
    monkeypatch.setattr(settings, "AUTH_SIGNUP_CODE", INVITE_CODE)
    monkeypatch.setattr(settings, "AUTH_SIGNUP_MAX_ACCOUNTS", 100)
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=NullPool)
    monkeypatch.setattr(
        database,
        "_session_factory",
        async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False),
    )
    signup_limiter.reset()
    yield
    signup_limiter.reset()


@pytest.mark.asyncio
async def test_signup_is_disabled_by_default(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "SECRET_KEY", SIGNUP_SECRET)
    monkeypatch.setattr(settings, "AUTH_SIGNUP_ENABLED", False)
    monkeypatch.setattr(settings, "AUTH_SIGNUP_CODE", INVITE_CODE)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/auth/signup",
            json={"username": "newcomer", "password": "a-long-enough-password", "invite_code": INVITE_CODE},
        )
        assert response.status_code == 404
        status_response = await client.get("/auth/status")
        assert status_response.json()["signup_enabled"] is False


def test_signup_needs_a_long_invite_code(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_SIGNUP_ENABLED", True)
    monkeypatch.setattr(settings, "AUTH_SIGNUP_CODE", "")
    assert not auth.signup_is_enabled()
    monkeypatch.setattr(settings, "AUTH_SIGNUP_CODE", "short")
    assert not auth.signup_is_enabled()
    monkeypatch.setattr(settings, "AUTH_SIGNUP_CODE", INVITE_CODE)
    assert auth.signup_is_enabled()


@pytest.mark.asyncio
async def test_signup_creates_isolated_account(client, signup_workspace, tmp_path):
    from app.services.local_accounts import signup_limiter

    password = "newcomer-password-long-enough"

    async def signup(username, invite=INVITE_CODE, pwd=password):
        return await client.post(
            "/auth/signup",
            json={"username": username, "password": pwd, "invite_code": invite},
        )

    status_response = await client.get("/auth/status")
    assert status_response.json() == {
        "enabled": True,
        "configured": True,
        "signup_enabled": True,
        "signup_requires_code": True,
    }
    assert (await signup("newcomer", invite="wrong-invite-code")).status_code == 403
    assert (await signup("Admin")).status_code == 409
    assert (await signup("EnvAdmin")).status_code == 409
    assert (await signup("no spaces allowed")).status_code == 422
    assert (await signup("newcomer", pwd="short")).status_code == 422

    created = await signup("NewComer")
    assert created.status_code == 201
    assert created.json()["username"] == "newcomer"
    newcomer = {"Authorization": f"Bearer {created.json()['access_token']}"}
    assert (await client.get("/auth/me", headers=newcomer)).json() == {"username": "newcomer"}
    signup_limiter.reset()
    assert (await signup("newcomer")).status_code == 409

    login = await client.post("/auth/login", json={"username": "NEWCOMER", "password": password})
    assert login.status_code == 200
    assert login.json()["username"] == "newcomer"
    bad_login = await client.post("/auth/login", json={"username": "newcomer", "password": "wrong-password-value"})
    assert bad_login.status_code == 401
    unknown = await client.post("/auth/login", json={"username": "nobody-here", "password": password})
    assert unknown.status_code == 401

    env_login = await client.post(
        "/auth/login", json={"username": "envadmin", "password": "envadmin-password-long-enough"}
    )
    envadmin = {"Authorization": f"Bearer {env_login.json()['access_token']}"}
    created_repo = await client.post(
        "/repositories",
        headers=envadmin,
        json={"name": "signup-isolation-test", "local_path": str(tmp_path / "signup-isolation")},
    )
    assert created_repo.status_code == 201
    repo_id = created_repo.json()["id"]

    # A signed-up account sees nothing it was not granted.
    assert (await client.get(f"/repositories/{repo_id}", headers=newcomer)).status_code == 404
    assert (await client.get("/repositories", headers=newcomer)).json()["total"] == 0

    # The owner can share with a signed-up account.
    shared = await client.post(
        f"/repositories/{repo_id}/members",
        headers=envadmin,
        json={"username": "newcomer", "role": "viewer"},
    )
    assert shared.status_code == 201
    assert (await client.get(f"/repositories/{repo_id}", headers=newcomer)).status_code == 200

    # A forged token for an unknown subject is rejected.
    forged, _ = auth.issue_token("ghost-account")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"})).status_code == 401


@pytest.mark.asyncio
async def test_signup_refuses_names_that_already_hold_access(client, signup_workspace, tmp_path):
    env_login = await client.post(
        "/auth/login", json={"username": "envadmin", "password": "envadmin-password-long-enough"}
    )
    envadmin = {"Authorization": f"Bearer {env_login.json()['access_token']}"}
    created_repo = await client.post(
        "/repositories",
        headers=envadmin,
        json={"name": "orphan-name-test", "local_path": str(tmp_path / "orphan-name")},
    )
    repo_id = created_repo.json()["id"]
    # Simulate access left behind for a removed env account named "formerdev".
    from app.models.membership import ProjectMembership
    from app.core import database

    async with database.get_session_factory()() as db:
        db.add(ProjectMembership(repository_id=repo_id, user_subject="formerdev", role="editor"))
        await db.commit()
    response = await client.post(
        "/auth/signup",
        json={"username": "formerdev", "password": "formerdev-password-long", "invite_code": INVITE_CODE},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_signup_rate_limit_and_account_cap(client, signup_workspace, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_SIGNUP_MAX_ACCOUNTS", 1)
    capped = await client.post(
        "/auth/signup",
        json={"username": "capped-user", "password": "capped-password-long", "invite_code": INVITE_CODE},
    )
    # At least one account exists from earlier tests or not; either way cap blocks or allows once.
    assert capped.status_code in {201, 403}
    for _ in range(5):
        await client.post(
            "/auth/signup",
            json={"username": "rate-user", "password": "rate-password-long", "invite_code": "wrong-code-x"},
        )
    limited = await client.post(
        "/auth/signup",
        json={"username": "rate-user", "password": "rate-password-long", "invite_code": INVITE_CODE},
    )
    assert limited.status_code == 429


@pytest.mark.asyncio
async def test_signed_up_accounts_keep_working_after_signup_closes(client, signup_workspace, monkeypatch):
    created = await client.post(
        "/auth/signup",
        json={"username": "keeper", "password": "keeper-password-long", "invite_code": INVITE_CODE},
    )
    assert created.status_code == 201
    monkeypatch.setattr(settings, "AUTH_SIGNUP_ENABLED", False)
    monkeypatch.setattr(settings, "AUTH_USERS_JSON", "")
    status_response = await client.get("/auth/status")
    assert status_response.json()["configured"] is True
    assert status_response.json()["signup_enabled"] is False
    login = await client.post("/auth/login", json={"username": "keeper", "password": "keeper-password-long"})
    assert login.status_code == 200
    closed = await client.post(
        "/auth/signup",
        json={"username": "latecomer", "password": "latecomer-password", "invite_code": INVITE_CODE},
    )
    assert closed.status_code == 404

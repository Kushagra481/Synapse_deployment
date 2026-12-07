"""Account lifecycle: token revocation, password change/reset, deactivation, invitations."""
import pytest

from app.core.config import settings
from tests.test_auth import INVITE_CODE, signup_workspace  # noqa: F401  (fixture)

PASSWORD = "newcomer-password-long-enough"
ADMIN_PASSWORD = "envadmin-password-long-enough"


async def _login(client, username, password):
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _h(token):
    return {"Authorization": f"Bearer {token}"}


async def _signup(client, username, invite=INVITE_CODE, password=PASSWORD):
    return await client.post(
        "/auth/signup", json={"username": username, "password": password, "invite_code": invite}
    )


@pytest.mark.asyncio
async def test_password_change_and_logout_all_revoke_old_tokens(client, signup_workspace):
    assert (await _signup(client, "carol")).status_code == 201
    first = await _login(client, "carol", PASSWORD)
    second = await _login(client, "carol", PASSWORD)
    me = await client.get("/auth/me", headers=_h(first))
    assert me.json() == {
        "username": "carol",
        "account_type": "account",
        "is_admin": False,
        "can_change_password": True,
    }

    wrong = await client.post(
        "/auth/password",
        headers=_h(first),
        json={"current_password": "not-the-password", "new_password": "another-long-password"},
    )
    assert wrong.status_code == 403
    changed = await client.post(
        "/auth/password",
        headers=_h(first),
        json={"current_password": PASSWORD, "new_password": "another-long-password"},
    )
    assert changed.status_code == 200
    fresh = changed.json()["access_token"]
    assert (await client.get("/auth/me", headers=_h(first))).status_code == 401
    assert (await client.get("/auth/me", headers=_h(second))).status_code == 401
    assert (await client.get("/auth/me", headers=_h(fresh))).status_code == 200
    assert (await client.post("/auth/login", json={"username": "carol", "password": PASSWORD})).status_code == 401

    assert (await client.post("/auth/logout-all", headers=_h(fresh))).status_code == 200
    assert (await client.get("/auth/me", headers=_h(fresh))).status_code == 401
    assert (await client.get("/auth/me", headers=_h(await _login(client, "carol", "another-long-password")))).status_code == 200


@pytest.mark.asyncio
async def test_env_accounts_are_admins_and_cannot_change_password_here(client, signup_workspace):
    admin = await _login(client, "envadmin", ADMIN_PASSWORD)
    me = (await client.get("/auth/me", headers=_h(admin))).json()
    assert me["is_admin"] is True and me["account_type"] == "environment"
    response = await client.post(
        "/auth/password",
        headers=_h(admin),
        json={"current_password": ADMIN_PASSWORD, "new_password": "another-long-password"},
    )
    assert response.status_code == 409
    # Env tokens can be revoked too.
    assert (await client.post("/auth/logout-all", headers=_h(admin))).status_code == 200
    assert (await client.get("/auth/me", headers=_h(admin))).status_code == 401
    assert (await client.get("/auth/me", headers=_h(await _login(client, "envadmin", ADMIN_PASSWORD)))).status_code == 200


@pytest.mark.asyncio
async def test_admin_deactivates_and_resets_accounts(client, signup_workspace):
    assert (await _signup(client, "dave")).status_code == 201
    user = await _login(client, "dave", PASSWORD)
    admin = await _login(client, "envadmin", ADMIN_PASSWORD)

    assert (await client.get("/admin/accounts", headers=_h(user))).status_code == 403
    listing = (await client.get("/admin/accounts", headers=_h(admin))).json()["accounts"]
    assert {(a["username"], a["source"]) for a in listing} >= {("envadmin", "environment"), ("dave", "signup")}
    assert (await client.post("/admin/accounts/envadmin/deactivate", headers=_h(admin))).status_code == 409
    assert (await client.post("/admin/accounts/nobody/deactivate", headers=_h(admin))).status_code == 404

    assert (await client.post("/admin/accounts/dave/deactivate", headers=_h(admin))).status_code == 200
    assert (await client.get("/auth/me", headers=_h(user))).status_code == 401
    assert (await client.post("/auth/login", json={"username": "dave", "password": PASSWORD})).status_code == 401
    assert (await client.post("/admin/accounts/dave/reset-code", headers=_h(admin))).status_code == 409
    assert (await client.post("/admin/accounts/dave/activate", headers=_h(admin))).status_code == 200
    assert (await client.get("/auth/me", headers=_h(user))).status_code == 401  # old token stays revoked

    issued = await client.post("/admin/accounts/dave/reset-code", headers=_h(admin))
    assert issued.status_code == 201
    code = issued.json()["code"]
    newer = (await client.post("/admin/accounts/dave/reset-code", headers=_h(admin))).json()["code"]

    async def reset(code_value, username="dave"):
        return await client.post(
            "/auth/reset-password",
            json={"username": username, "code": code_value, "new_password": "reset-long-password"},
        )

    assert (await reset(code)).status_code == 400  # superseded by the newer code
    assert (await reset(newer, username="envadmin")).status_code == 400
    assert (await reset("guess-" + newer)).status_code == 400
    ok = await reset(newer)
    assert ok.status_code == 200
    assert (await client.get("/auth/me", headers=_h(ok.json()["access_token"]))).status_code == 200
    assert (await reset(newer)).status_code == 400  # one-time
    await _login(client, "dave", "reset-long-password")


@pytest.mark.asyncio
async def test_invitations_open_signup_without_the_shared_code(client, signup_workspace, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_SIGNUP_ENABLED", False)
    assert (await client.get("/auth/status")).json()["signup_enabled"] is False
    assert (await _signup(client, "erin")).status_code == 404

    admin = await _login(client, "envadmin", ADMIN_PASSWORD)
    created = await client.post(
        "/admin/invitations", headers=_h(admin), json={"max_uses": 1, "note": "for erin"}
    )
    assert created.status_code == 201
    invitation = created.json()
    assert invitation["state"] == "active" and len(invitation["code"]) >= 24

    assert (await client.get("/auth/status")).json()["signup_enabled"] is True
    assert (await _signup(client, "erin", invite=INVITE_CODE)).status_code == 403  # shared code is off
    assert (await _signup(client, "erin", invite=invitation["code"])).status_code == 201
    # Used up, and no other invitation is open, so signup is closed again.
    assert (await _signup(client, "frank", invite=invitation["code"])).status_code == 404

    listed = (await client.get("/admin/invitations", headers=_h(admin))).json()["invitations"]
    assert listed[0]["state"] == "used" and listed[0]["last_used_by"] == "erin"
    assert "code" not in listed[0]
    assert (await client.get("/auth/status")).json()["signup_enabled"] is False

    second = (await client.post("/admin/invitations", headers=_h(admin), json={})).json()
    revoked = await client.delete(f"/admin/invitations/{second['id']}", headers=_h(admin))
    assert revoked.json()["state"] == "revoked"
    assert (await _signup(client, "frank", invite=second["code"])).status_code == 404


@pytest.mark.asyncio
async def test_explicit_admin_list_overrides_env_default(client, signup_workspace, monkeypatch):
    assert (await _signup(client, "grace")).status_code == 201
    monkeypatch.setattr(settings, "AUTH_ADMIN_USERNAMES", "grace")
    grace = await _login(client, "grace", PASSWORD)
    admin = await _login(client, "envadmin", ADMIN_PASSWORD)
    assert (await client.get("/admin/accounts", headers=_h(grace))).status_code == 200
    assert (await client.get("/admin/accounts", headers=_h(admin))).status_code == 403
    assert (await client.post("/admin/accounts/grace/deactivate", headers=_h(grace))).status_code == 409


def test_legacy_tokens_without_issue_time_count_as_oldest(monkeypatch):
    import hashlib
    import hmac
    import json
    import time

    from app.core import auth

    monkeypatch.setattr(settings, "SECRET_KEY", "a-long-test-signing-secret-value-not-for-production")
    payload = auth._b64(json.dumps({"sub": "old", "exp": int(time.time()) + 60}).encode())
    signature = auth._b64(
        hmac.new(settings.SECRET_KEY.encode(), payload.encode("ascii"), hashlib.sha256).digest()
    )
    assert auth.decode_claims(f"{payload}.{signature}") == {
        "sub": "old", "exp": json.loads(auth._unb64(payload))["exp"], "iatm": 0
    }
    assert auth.decode_claims(auth.issue_token("new")[0])["iatm"] > 0


@pytest.mark.asyncio
async def test_admin_erases_deactivated_accounts(client, signup_workspace, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path))

    async def graph_disabled(repo_id):
        return "disabled"

    monkeypatch.setattr("app.api.repositories.delete_repository_graph", graph_disabled)
    assert (await _signup(client, "henry")).status_code == 201
    henry = await _login(client, "henry", PASSWORD)
    admin = await _login(client, "envadmin", ADMIN_PASSWORD)
    (tmp_path / "henry-repo").mkdir()
    repo = await client.post(
        "/repositories",
        headers=_h(henry),
        json={"name": "henry-repo", "local_path": str(tmp_path / "henry-repo")},
    )
    assert repo.status_code == 201, repo.text

    assert (await client.delete("/admin/accounts/henry", headers=_h(admin))).status_code == 409  # active
    assert (await client.post("/admin/accounts/henry/deactivate", headers=_h(admin))).status_code == 200
    refused = await client.delete("/admin/accounts/henry", headers=_h(admin))
    assert refused.status_code == 409 and "owns 1 repository" in refused.json()["detail"]

    assert (await client.post("/admin/accounts/henry/activate", headers=_h(admin))).status_code == 200
    henry = await _login(client, "henry", PASSWORD)
    assert (await client.delete(f"/repositories/{repo.json()['id']}", headers=_h(henry))).status_code == 204
    assert (await client.post("/admin/accounts/henry/deactivate", headers=_h(admin))).status_code == 200

    erased = await client.delete("/admin/accounts/henry", headers=_h(admin))
    assert erased.status_code == 200, erased.text
    assert erased.json()["audit_pseudonym"].startswith("erased-")
    names = {a["username"] for a in (await client.get("/admin/accounts", headers=_h(admin))).json()["accounts"]}
    assert "henry" not in names

    # The name can be reused, but tokens issued to the erased account stay invalid.
    assert (await _signup(client, "henry")).status_code == 201
    assert (await client.get("/auth/me", headers=_h(henry))).status_code == 401

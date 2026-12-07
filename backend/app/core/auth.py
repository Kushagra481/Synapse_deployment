"""Signed bearer authentication for workspace users.

Passwords are stored as scrypt verifiers, never as plaintext. Tokens are
short-lived and signed with the deployment SECRET_KEY. AUTH_USERS_JSON is an
optional username-to-verifier map; the legacy single-user settings remain
supported for existing deployments. Optional invite-code signup stores
additional accounts in the database (see app.services.local_accounts).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

from app.core.config import settings


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _valid_password_verifier(encoded: str) -> bool:
    try:
        algorithm, n_raw, r_raw, p_raw, salt_raw, digest_raw = encoded.split("$", 5)
        return (
            algorithm == "scrypt"
            and 2**14 <= int(n_raw) <= 2**18
            and int(r_raw) == 8
            and int(p_raw) == 1
            and len(_unb64(salt_raw)) >= 16
            and len(_unb64(digest_raw)) >= 32
        )
    except (ValueError, TypeError):
        return False


def configured_users() -> dict[str, str]:
    """Return configured usernames and scrypt verifiers, or an empty map if invalid."""
    raw = settings.AUTH_USERS_JSON.strip()
    if raw:
        if len(raw) > 65536:
            return {}
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        if not isinstance(value, dict) or not 1 <= len(value) <= 100:
            return {}
        users: dict[str, str] = {}
        for username, verifier in value.items():
            if (
                not isinstance(username, str)
                or not username
                or username != username.strip()
                or len(username) > 255
                or not isinstance(verifier, str)
                or not _valid_password_verifier(verifier)
            ):
                return {}
            users[username] = verifier
        return users

    username = settings.AUTH_USERNAME
    verifier = settings.AUTH_PASSWORD_HASH
    if username.strip() and _valid_password_verifier(verifier):
        return {username: verifier}
    return {}


def secret_is_valid() -> bool:
    return (
        len(settings.SECRET_KEY.encode("utf-8")) >= 32
        and settings.SECRET_KEY != "dev-secret-key-change-in-production"
    )


def signup_is_enabled() -> bool:
    """Self-service signup requires an explicit opt-in plus an invite code."""
    return bool(
        settings.AUTH_SIGNUP_ENABLED
        and len(settings.AUTH_SIGNUP_CODE.strip()) >= 12
        and settings.AUTH_SIGNUP_MAX_ACCOUNTS > 0
    )


def signup_code_matches(candidate: str) -> bool:
    expected = settings.AUTH_SIGNUP_CODE.strip().encode("utf-8")
    return bool(expected) and hmac.compare_digest(candidate.strip().encode("utf-8"), expected)


def auth_is_configured() -> bool:
    """Cheap synchronous check: a valid secret plus env accounts or open signup.

    Database-backed accounts are considered by
    ``app.services.local_accounts.auth_ready``, which callers on async paths use.
    """
    return bool(secret_is_valid() and (configured_users() or signup_is_enabled()))


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024
    )
    return f"scrypt$32768$8$1${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n_raw, r_raw, p_raw, salt_raw, digest_raw = encoded.split("$", 5)
        n, r, p = int(n_raw), int(r_raw), int(p_raw)
        if (
            algorithm != "scrypt"
            or n < 2**14
            or n > 2**18
            or r != 8
            or p != 1
        ):
            return False
        expected = _unb64(digest_raw)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_unb64(salt_raw),
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=256 * 1024 * 1024,
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, MemoryError):
        return False


def issue_token(username: str) -> tuple[str, int]:
    expires_at = int(time.time()) + max(300, min(settings.AUTH_TOKEN_TTL_SECONDS, 604800))
    payload = _b64(
        json.dumps(
            {"sub": username, "exp": expires_at, "iatm": int(time.time() * 1000)},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signature = _b64(
        hmac.new(settings.SECRET_KEY.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{payload}.{signature}", expires_at


def decode_token(token: str) -> str | None:
    """Return the token subject if the signature and expiry are valid.

    This does not check that the account still exists; callers must do that.
    """
    claims = decode_claims(token)
    return claims["sub"] if claims else None


def decode_claims(token: str) -> dict | None:
    """Return verified claims ({"sub", "exp", "iatm"}) or None."""
    try:
        payload, signature = token.split(".", 1)
        expected_signature = _b64(
            hmac.new(
                settings.SECRET_KEY.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
            ).digest()
        )
        if not hmac.compare_digest(signature, expected_signature):
            return None
        claims = json.loads(_unb64(payload))
        username = claims.get("sub")
        expiration = claims.get("exp")
        if (
            not isinstance(username, str)
            or not username
            or not isinstance(expiration, int)
            or expiration <= int(time.time())
        ):
            return None
        issued = claims.get("iatm")
        return {"sub": username, "exp": expiration, "iatm": issued if isinstance(issued, int) else 0}
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def verify_token(token: str) -> str | None:
    """Verify a token for an environment-configured account only."""
    username = decode_token(token)
    if username is None or username not in configured_users():
        return None
    return username


_dummy_verifier: str | None = None


def dummy_verifier() -> str:
    """A throwaway verifier so unknown usernames cost the same scrypt work."""
    global _dummy_verifier
    if _dummy_verifier is None:
        _dummy_verifier = hash_password(secrets.token_urlsafe(24))
    return _dummy_verifier

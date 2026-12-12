import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import Environment, Settings
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

SETTINGS = Settings()
SECRET = SETTINGS.require_jwt_secret()


def _claims(**overrides: object) -> dict[str, object]:
    now = datetime.now(UTC)
    claims: dict[str, object] = {
        "sub": str(uuid.uuid4()),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=5),
        "iss": SETTINGS.jwt_issuer,
        "aud": SETTINGS.jwt_audience,
        "typ": "access",
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def test_hash_and_verify() -> None:
    h = hash_password("a-long-enough-password")
    assert h.startswith("$argon2id$")
    assert verify_password("a-long-enough-password", h)
    assert not verify_password("wrong-password-value", h)


def test_verify_without_hash_is_false() -> None:
    assert not verify_password("anything-at-all-here", None)
    assert not verify_password("anything-at-all-here", "not-a-hash")


def test_short_password_rejected() -> None:
    with pytest.raises(ValueError, match="at least"):
        hash_password("short")


def test_token_roundtrip() -> None:
    user_id = uuid.uuid4()
    issued = create_access_token(user_id, SETTINGS)
    assert issued.expires_in_seconds == SETTINGS.access_token_ttl_minutes * 60
    assert decode_access_token(issued.token, SETTINGS) == user_id


def test_token_carries_no_tenant_claim() -> None:
    token = create_access_token(uuid.uuid4(), SETTINGS).token
    assert "tenant" not in str(jwt.decode(token, options={"verify_signature": False}))


@pytest.mark.parametrize(
    "token",
    [
        jwt.encode(_claims(exp=datetime.now(UTC) - timedelta(seconds=1)), SECRET, "HS256"),
        jwt.encode(_claims(), "x" * 40, "HS256"),  # wrong key
        jwt.encode(_claims(aud="someone-else"), SECRET, "HS256"),
        jwt.encode(_claims(iss="evil"), SECRET, "HS256"),
        jwt.encode(_claims(typ="refresh"), SECRET, "HS256"),
        jwt.encode(_claims(typ=None), SECRET, "HS256"),
        jwt.encode(_claims(sub="not-a-uuid"), SECRET, "HS256"),
        jwt.encode(_claims(sub=None), SECRET, "HS256"),
        jwt.encode(_claims(), SECRET * 2, "HS512"),  # algorithm not allowed
        jwt.encode(_claims(), None, "none"),  # unsigned
        "not.a.token",
        "",
    ],
    ids=[
        "expired",
        "wrong-key",
        "aud",
        "iss",
        "typ-refresh",
        "typ-missing",
        "sub-bad",
        "sub-missing",
        "alg-hs512",
        "alg-none",
        "garbage",
        "empty",
    ],
)
def test_invalid_tokens_rejected(token: str) -> None:
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, SETTINGS)


def test_missing_or_weak_secret_refused() -> None:
    with pytest.raises(RuntimeError, match="not set"):
        Settings(jwt_secret_key=None).require_jwt_secret()
    with pytest.raises(RuntimeError, match="at least 32"):
        Settings(jwt_secret_key="short").require_jwt_secret()  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="placeholder"):
        Settings(
            environment=Environment.PRODUCTION,
            jwt_secret_key="change-me-" + "x" * 40,  # type: ignore[arg-type]
        ).require_jwt_secret()


def test_app_refuses_to_start_without_secret() -> None:
    from app.main import create_app

    with pytest.raises(RuntimeError):
        create_app(Settings(jwt_secret_key=None), readiness_checks=[])

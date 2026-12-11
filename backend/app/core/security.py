"""Password hashing (argon2id) and access tokens (JWT).

The token carries only the user ID. Tenant and role are always reloaded from the database
on each request, so a token can never grant access to another tenant, and disabling a
user takes effect immediately.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

_hasher = PasswordHasher()  # argon2id with library defaults (RFC 9106 low-memory profile)
# Verified when the user does not exist, so response time doesn't reveal which emails exist.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-equalisation")

MIN_PASSWORD_LENGTH = 12


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@dataclass(frozen=True)
class IssuedToken:
    token: str
    expires_in_seconds: int


class InvalidTokenError(Exception):
    """Raised for any malformed, expired or wrongly signed token. No detail is exposed."""


def create_access_token(user_id: uuid.UUID, settings: Settings) -> IssuedToken:
    now = datetime.now(UTC)
    ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    claims = {
        "sub": str(user_id),
        "iat": now,
        "nbf": now,
        "exp": now + ttl,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "typ": "access",
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(claims, settings.require_jwt_secret(), algorithm=settings.jwt_algorithm)
    return IssuedToken(token=token, expires_in_seconds=int(ttl.total_seconds()))


def decode_access_token(token: str, settings: Settings) -> uuid.UUID:
    """Validate signature, algorithm, expiry, issuer and audience; return the user ID."""
    try:
        claims = jwt.decode(
            token,
            settings.require_jwt_secret(),
            algorithms=[settings.jwt_algorithm],  # fixed list: rejects "none"/alg confusion
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "exp", "iat", "iss", "aud"]},
        )
        if claims.get("typ") != "access":
            raise InvalidTokenError
        return uuid.UUID(str(claims["sub"]))
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise InvalidTokenError from exc

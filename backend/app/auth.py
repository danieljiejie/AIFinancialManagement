from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import RefreshSession, User, utc_now
from app.schemas import TokenPairResponse, UserInfo
from app.settings import Settings, get_settings

JWT_ALGORITHM = "HS256"

_password_hasher = PasswordHasher()
_bearer_scheme = HTTPBearer(auto_error=False)


class AuthError(Exception):
    """Authentication or authorization error mapped to HTTP 401 AUTH_REQUIRED."""

    def __init__(
        self,
        message: str = "Authentication required.",
        *,
        code: str = "AUTH_REQUIRED",
        status_code: int = 401,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def normalize_email(email: str) -> str:
    """Normalize an email address for storage and lookup."""
    return email.strip().lower()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def hash_refresh_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of an opaque refresh token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def create_access_token(
    user_id: str,
    email: str,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> tuple[str, datetime, int]:
    """Create a signed JWT access token and return ``(token, expires_at, expires_in_seconds)``."""
    cfg = settings or get_settings()
    issued_at = now or utc_now()
    expires_in = cfg.access_token_ttl_minutes * 60
    expires_at = issued_at + timedelta(seconds=expires_in)
    payload = {
        "sub": user_id,
        "email": email,
        "type": "access",
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, cfg.token_signing_key, algorithm=JWT_ALGORITHM)
    return token, expires_at, expires_in


def decode_access_token(
    token: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Decode and validate a signed JWT access token."""
    cfg = settings or get_settings()
    try:
        payload = jwt.decode(
            token,
            cfg.token_signing_key,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Access token has expired.") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("Invalid access token.") from exc

    if payload.get("type") != "access" or not payload.get("sub"):
        raise AuthError("Invalid access token.")
    return payload


def authenticate_user(db: Session, email: str, password: str) -> User:
    """Validate email/password credentials and return the matching User."""
    normalized = normalize_email(email)
    user = db.scalar(select(User).where(User.email == normalized))
    if user is None or not verify_password(password, user.password_hash):
        raise AuthError("Invalid email or password.")
    return user


def create_refresh_session(
    db: Session,
    user: User,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> tuple[str, RefreshSession]:
    """Create and stage a new ``RefreshSession`` row with an opaque refresh token."""
    cfg = settings or get_settings()
    issued_at = now or utc_now()
    raw_token = generate_refresh_token()
    session_row = RefreshSession(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_token),
        expires_at=issued_at + timedelta(days=cfg.refresh_token_ttl_days),
        created_at=issued_at,
    )
    db.add(session_row)
    db.flush()
    return raw_token, session_row


def issue_token_pair(
    db: Session,
    user: User,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
    include_user: bool = True,
) -> TokenPairResponse:
    """Issue a new access + refresh token pair and persist the refresh session."""
    cfg = settings or get_settings()
    issued_at = now or utc_now()
    access_token, expires_at, expires_in = create_access_token(
        user.id, user.email, settings=cfg, now=issued_at
    )
    raw_refresh, _ = create_refresh_session(db, user, settings=cfg, now=issued_at)
    db.commit()
    return TokenPairResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=expires_in,
        expires_at=expires_at,
        user=UserInfo.model_validate(user) if include_user else None,
    )


def _ensure_utc_compare(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def rotate_refresh_token(
    db: Session,
    raw_refresh_token: str,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> TokenPairResponse:
    """Rotate an opaque refresh token, revoking the prior session atomically.

    If a previously revoked refresh token is presented again (potential theft/replay),
    all active refresh sessions for that user are revoked immediately.
    """
    cfg = settings or get_settings()
    current_time = now or utc_now()
    token_hash = hash_refresh_token(raw_refresh_token)

    stmt = select(RefreshSession).where(RefreshSession.token_hash == token_hash)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    session_row = db.scalar(stmt)
    if session_row is None:
        raise AuthError("Invalid refresh token.")

    if session_row.revoked_at is not None:
        # Refresh token reuse detected: revoke all remaining active sessions for this user.
        active_sessions = db.scalars(
            select(RefreshSession).where(
                RefreshSession.user_id == session_row.user_id,
                RefreshSession.revoked_at.is_(None),
            )
        ).all()
        for active in active_sessions:
            active.revoked_at = current_time
        db.commit()
        raise AuthError("Refresh token has already been used or revoked.")

    if _ensure_utc_compare(session_row.expires_at) <= _ensure_utc_compare(current_time):
        session_row.revoked_at = current_time
        db.commit()
        raise AuthError("Refresh token has expired.")

    user = db.get(User, session_row.user_id)
    if user is None:
        raise AuthError("User account not found.")

    access_token, expires_at, expires_in = create_access_token(
        user.id, user.email, settings=cfg, now=current_time
    )
    new_raw_refresh, new_session = create_refresh_session(db, user, settings=cfg, now=current_time)
    session_row.revoked_at = current_time
    session_row.replaced_by_id = new_session.id
    db.commit()

    return TokenPairResponse(
        access_token=access_token,
        refresh_token=new_raw_refresh,
        expires_in=expires_in,
        expires_at=expires_at,
        user=UserInfo.model_validate(user),
    )


def revoke_refresh_token(
    db: Session,
    raw_refresh_token: str,
    *,
    now: datetime | None = None,
) -> bool:
    """Revoke a refresh session if it exists and is still active."""
    current_time = now or utc_now()
    token_hash = hash_refresh_token(raw_refresh_token)
    session_row = db.scalar(select(RefreshSession).where(RefreshSession.token_hash == token_hash))
    if session_row is None:
        return False
    if session_row.revoked_at is None:
        session_row.revoked_at = current_time
        db.commit()
    return True


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency resolving the authenticated User from a Bearer JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthError("Missing bearer access token.")

    payload = decode_access_token(credentials.credentials)
    user_id = str(payload["sub"])
    user = db.get(User, user_id)
    if user is None:
        raise AuthError("Authenticated user no longer exists.")
    return user

"""Authentication, password hashing, JWT issuance/verification, and RBAC helpers."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.config import AppSettings
from src.database.models import RevokedToken, UserProfile

JWT_ISSUER = "research-internship-intelligence"
VALID_ROLES = {"student", "admin"}

bearer_scheme = HTTPBearer(auto_error=False)


class RegisterRequest(BaseModel):
    """Public student registration payload (role is always assigned server-side)."""

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8, max_length=72)
    full_name: str | None = Field(default=None, max_length=255)
    educational_level: str = Field(default="Undergraduate", max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Invalid email address format")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must not exceed 72 UTF-8 bytes")
        return v


class LoginRequest(BaseModel):
    """Email and password login payload."""

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=72)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()


class TokenResponse(BaseModel):
    """JWT access token response."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict[str, Any]


def resolve_jwt_secret(settings: AppSettings) -> str:
    """Resolve JWT signing key; require RII_JWT_SECRET outside test mode."""
    secret = (settings.rii_jwt_secret or "").strip()
    is_test = settings.rii_env.strip().lower() == "test"
    if not secret:
        if is_test:
            return secrets.token_urlsafe(32)
        raise RuntimeError(
            "RII_JWT_SECRET must be configured (minimum 32 characters) outside RII_ENV=test."
        )
    if not is_test and len(secret) < 32:
        raise RuntimeError("RII_JWT_SECRET must be at least 32 characters long outside test mode.")
    return secret


def hash_password(password: str) -> str:
    """Hash a plaintext password with bcrypt."""
    encoded = password.encode("utf-8")
    if len(encoded) < 8 or len(encoded) > 72:
        raise ValueError("Password must be between 8 and 72 UTF-8 bytes.")
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    plain_bytes = plain_password.encode("utf-8")
    if len(plain_bytes) > 72:
        return False
    try:
        return bcrypt.checkpw(plain_bytes, password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(
    user: UserProfile,
    *,
    secret: str,
    algorithm: str = "HS256",
    expire_minutes: int = 60,
) -> tuple[str, str, datetime]:
    """Create a signed JWT access token and return (token, jti, expires_at)."""
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=expire_minutes)
    jti = uuid.uuid4().hex
    payload = {
        "sub": str(user.id),
        "role": user.role or "student",
        "tv": int(user.token_version or 1),
        "jti": jti,
        "iss": JWT_ISSUER,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=algorithm)
    return token, jti, expires_at


def decode_access_token(
    token: str,
    *,
    secret: str,
    algorithm: str = "HS256",
) -> dict[str, Any]:
    """Decode and validate a JWT access token."""
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[algorithm],
            issuer=JWT_ISSUER,
            options={"require": ["exp", "sub", "jti", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return payload


def get_token_claims(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, Any]:
    """Extract and validate Bearer JWT claims from the Authorization header."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    secret: str = request.app.state.jwt_secret
    algorithm: str = request.app.state.config.settings.rii_jwt_algorithm
    return decode_access_token(credentials.credentials, secret=secret, algorithm=algorithm)


def authenticate_user_from_claims(session: Session, claims: dict[str, Any]) -> UserProfile:
    """Verify token is not revoked and return the active UserProfile."""
    jti = claims.get("jti")
    sub = claims.get("sub")
    if not jti or not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token claims",
            headers={"WWW-Authenticate": "Bearer"},
        )

    revoked = session.get(RevokedToken, jti)
    if revoked is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = int(sub)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = session.get(UserProfile, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )
    if int(claims.get("tv", -1)) != int(user.token_version or 1):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token is no longer valid",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def user_public_summary(user: UserProfile) -> dict[str, Any]:
    """Return safe user metadata without sensitive fields like password_hash."""
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role or "student",
        "is_active": bool(user.is_active),
    }


def find_user_by_email(session: Session, email: str) -> UserProfile | None:
    """Case-insensitive lookup of a UserProfile by email."""
    normalized = email.strip().lower()
    if not normalized:
        return None
    return session.scalar(
        select(UserProfile).where(func.lower(func.trim(UserProfile.email)) == normalized)
    )

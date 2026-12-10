import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from threading import Lock
from time import time_ns

import bcrypt
import jwt
from jwt.exceptions import InvalidTokenError
from settings import app_environment, hosted

DEVELOPMENT_ADMIN_PASSWORD = "Admin@123"

PASSWORD_PREFIX = "bcrypt-sha256:"

DEVELOPMENT_JWT_SECRET = 'dev-only-change-MEDILOCKER_JWT_SECRET-in-production-min-32-chars'
JWT_SECRET_KEY = os.environ.get("MEDILOCKER_JWT_SECRET", DEVELOPMENT_JWT_SECRET)
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_DAYS = 7
_session_time_lock = Lock()
_last_session_time_us = 0


def session_time_us() -> int:
    # Fast successive requests can share a Windows clock tick. Keep decisions and
    # token issuance ordered within the API process without weakening the cutoff.
    global _last_session_time_us
    with _session_time_lock:
        _last_session_time_us = max(time_ns() // 1_000, _last_session_time_us + 1)
        return _last_session_time_us


def validate_production_jwt_secret() -> None:
    if JWT_SECRET_KEY == DEVELOPMENT_JWT_SECRET or len(JWT_SECRET_KEY.strip().encode("utf-8")) < 32:
        raise RuntimeError("A production JWT secret of at least 32 bytes is required")


def hash_password(plain_password: str) -> str:
    digest = sha256(plain_password.encode("utf-8")).hexdigest().encode("ascii")
    return PASSWORD_PREFIX + bcrypt.hashpw(digest, bcrypt.gensalt()).decode("ascii")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        if password_hash.startswith(PASSWORD_PREFIX):
            digest = sha256(plain_password.encode("utf-8")).hexdigest().encode("ascii")
            return bcrypt.checkpw(digest, password_hash[len(PASSWORD_PREFIX):].encode("ascii"))
        # Existing Passlib bcrypt credentials used bcrypt's 72-byte input limit.
        return bcrypt.checkpw(plain_password.encode("utf-8")[:72], password_hash.encode("ascii"))
    except (AttributeError, ValueError):
        return False


def decode_access_token(token: str) -> dict:
    if hosted():
        return jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM], issuer="vritan",
                          audience=f"vritan-{app_environment()}", options={"require": ["exp", "iat", "sub", "role"]})
    return jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])


def create_access_token(
    *,
    user_id: int,
    role: str,
    email: str | None,
    mobile: str | None,
    is_verified: bool,
    session_id: str | None = None,
    organization_id: int | None = None,
    branch_id: int | None = None,
    expires_at: datetime | None = None,
    session_issued_us: int | None = None,
    sign_in_method: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    expire = expires_at or now + (timedelta(hours=2) if hosted() else timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS))
    payload = {
        "sub": str(user_id),
        "role": role,
        "email": (email or "") or None,
        "mobile": (mobile or "") or None,
        "is_verified": is_verified,
        "exp": expire,
        "iat": now,
        "session_issued_us": session_time_us() if session_issued_us is None else session_issued_us,
    }
    if session_id:
        payload.update(sid=session_id, organization_id=organization_id, branch_id=branch_id)
        if sign_in_method in {"google", "phone", "conventional"}:
            payload["sign_in_method"] = sign_in_method
    if hosted():
        payload.update(iss="vritan", aud=f"vritan-{app_environment()}")
        payload.pop("email")
        payload.pop("mobile")
    return jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)


from fastapi import Header, HTTPException, status, Depends
from sqlalchemy.orm import Session
from database import get_db
from models import Admin, User


def reject_default_admin_password(db: Session):
    active_credentials = db.query(Admin.password).filter(Admin.is_active.is_(True)).all()
    if any(verify_password(DEVELOPMENT_ADMIN_PASSWORD, row.password) for row in active_credentials):
        raise RuntimeError("Replace or disable the development administrator credential before production startup")


def get_current_user(
    authorization: str | None = Header(None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authorization header",
        )
    token = authorization.split(" ")[1]
    try:
        payload = decode_access_token(token)
        user_id = int(payload.get("sub"))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    user = db.query(User).filter(User.id == user_id).first()
    if not user or user.role != payload.get("role"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return user


__all__ = [
    "InvalidTokenError",
    "create_access_token",
    "decode_access_token",
    "hash_password",
    "verify_password",
    "get_current_user",
]

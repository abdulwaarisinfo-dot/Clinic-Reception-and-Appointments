"""Admin authentication: bcrypt-hashed password, signed session cookie."""
from __future__ import annotations

import hmac
from functools import lru_cache

import bcrypt
from fastapi import Request

from app.config import get_settings


class AuthRequired(Exception):
    pass


def _pw_bytes(pw: str) -> bytes:
    return pw.encode()[:72]  # bcrypt ignores/forbids bytes beyond 72


@lru_cache
def _admin_hash() -> bytes:
    # The plaintext lives only in .env; we compare against a hash computed once at first use.
    return bcrypt.hashpw(_pw_bytes(get_settings().ADMIN_PASSWORD), bcrypt.gensalt())


def verify_login(email: str, password: str) -> bool:
    s = get_settings()
    email_ok = hmac.compare_digest(email.strip().lower().encode(), s.ADMIN_EMAIL.strip().lower().encode())
    pw_ok = bcrypt.checkpw(_pw_bytes(password), _admin_hash())  # always run: no timing hint about the email
    return email_ok and pw_ok


def require_admin(request: Request) -> str:
    email = request.session.get("admin")
    if not email:
        raise AuthRequired()
    return email


def check_api_key(provided: str | None) -> bool:
    return bool(provided) and hmac.compare_digest(provided.encode(), get_settings().API_KEY.encode())

"""Authentication, password hashing, JWT validation, and tenant authorization."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from jwt import PyJWKClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.db import apply_tenant_rls_context, get_db
from backend.app.models import Membership, Organization, User

PBKDF2_ITERATIONS = 210_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash:
        return False
    try:
        algo, iter_str, salt, expected_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def create_access_token(
    *,
    user_id: str,
    email: str,
    active_org_id: str,
    settings: Settings | None = None,
) -> str:
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "email": email,
        "org_id": active_org_id,
        "iss": "invoiceai",
        "aud": "invoiceai-api",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=cfg.access_token_ttl_minutes)).timestamp()),
    }
    return jwt.encode(payload, cfg.app_secret_key, algorithm="HS256")


@lru_cache(maxsize=4)
def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url)


def decode_and_verify_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    # First try local InvoiceAI JWT
    try:
        unverified_hdr = jwt.get_unverified_header(token)
        unverified_claims = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Malformed authentication token."},
        ) from exc

    iss = str(unverified_claims.get("iss") or "")
    if cfg.supabase_url and iss.startswith(cfg.supabase_url.rstrip("/")):
        jwks_url = f"{cfg.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
        expected_iss = f"{cfg.supabase_url.rstrip('/')}/auth/v1"
        try:
            alg = unverified_hdr.get("alg", "RS256")
            if alg == "HS256" and cfg.app_secret_key:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"code": "UNSUPPORTED_JWT_ALG", "message": "Asymmetric Supabase JWKS required."},
                )
            signing_key = _get_jwks_client(jwks_url).get_signing_key_from_jwt(token)
            return jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "ES256"],
                audience=cfg.supabase_jwt_audience,
                issuer=expected_iss,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "SESSION_EXPIRED", "message": "Session expired. Please sign in again."},
            ) from exc
        except jwt.PyJWTError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "INVALID_TOKEN", "message": "Invalid Supabase token signature or claims."},
            ) from exc

    try:
        return jwt.decode(
            token,
            cfg.app_secret_key,
            algorithms=["HS256"],
            audience="invoiceai-api",
            issuer="invoiceai",
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "SESSION_EXPIRED", "message": "Session expired. Please sign in again."},
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Invalid authentication token."},
        ) from exc


@dataclass
class AuthContext:
    user_id: str | None
    email: str
    full_name: str
    organization_id: str
    organization: Organization
    role: str
    is_sample: bool = False


def _extract_bearer_token(request: Request, authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    cookie_tok = request.cookies.get("invoiceai_token")
    if cookie_tok:
        return cookie_tok.strip()
    return None


def require_auth_context(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
) -> AuthContext:
    token = _extract_bearer_token(request, authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_REQUIRED", "message": "Authentication required."},
        )

    claims = decode_and_verify_token(token)
    sub = str(claims["sub"])
    email = str(claims.get("email") or "").lower()

    user = db.scalar(
        select(User).where((User.id == sub) | (User.external_auth_sub == sub))
    )
    if user is None and email:
        user = db.scalar(select(User).where(User.email == email))
        if user is not None and not user.external_auth_sub and sub != user.id:
            user.external_auth_sub = sub
            db.flush()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "USER_NOT_FOUND", "message": "Authenticated user has no workspace account."},
        )

    requested_org_id = x_organization_id or claims.get("org_id")
    memberships = db.scalars(
        select(Membership).where(Membership.user_id == user.id)
    ).all()
    if not memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "NO_WORKSPACE", "message": "No workspace membership found."},
        )

    chosen: Membership | None = None
    if requested_org_id:
        for m in memberships:
            if m.organization_id == requested_org_id:
                chosen = m
                break
        if chosen is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "FORBIDDEN_WORKSPACE", "message": "Access denied for this workspace."},
            )
    else:
        chosen = memberships[0]

    org = db.get(Organization, chosen.organization_id)
    if org is None or org.is_sample:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN_WORKSPACE", "message": "Workspace unavailable."},
        )

    apply_tenant_rls_context(db, org.id)
    return AuthContext(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        organization_id=org.id,
        organization=org,
        role=chosen.role,
        is_sample=False,
    )


def require_reviewer_role(ctx: AuthContext = Depends(require_auth_context)) -> AuthContext:
    if ctx.role not in ("ADMIN", "REVIEWER"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "INSUFFICIENT_ROLE", "message": "Reviewer or Admin role required."},
        )
    return ctx


def require_admin_role(ctx: AuthContext = Depends(require_auth_context)) -> AuthContext:
    if ctx.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ADMIN_REQUIRED", "message": "Admin role required for this setting."},
        )
    return ctx

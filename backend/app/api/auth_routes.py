"""Authentication and workspace onboarding routes."""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth import (
    AuthContext,
    create_access_token,
    hash_password,
    require_auth_context,
    verify_password,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.models import Membership, Organization, TolerancePolicy, User
from backend.app.schemas import (
    AuthResponse,
    LoginRequest,
    OrganizationOut,
    RegisterRequest,
    UserProfile,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"
    return f"{base[:48]}-{uuid.uuid4().hex[:6]}"


def _list_user_orgs(db: Session, user_id: str) -> list[OrganizationOut]:
    rows = db.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == user_id, Organization.is_sample.is_(False))
        .order_by(Organization.created_at.asc())
    ).all()
    return [
        OrganizationOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            base_currency=org.base_currency,
            timezone=org.timezone,
            retention_days=org.retention_days,
            is_sample=org.is_sample,
            role=role,
        )
        for org, role in rows
    ]


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register_account(
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    email_norm = payload.email.strip().lower()
    if "@" not in email_norm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_EMAIL", "message": "Enter a valid work email address."},
        )
    existing = db.scalar(select(User).where(User.email == email_norm))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "EMAIL_EXISTS", "message": "An account with this email already exists."},
        )

    user = User(
        email=email_norm,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.flush()

    org = Organization(
        name=payload.workspace_name.strip(),
        slug=_slugify(payload.workspace_name),
        base_currency=payload.base_currency.upper(),
        timezone="Asia/Kolkata",
        retention_days=365,
        is_sample=False,
    )
    db.add(org)
    db.flush()

    membership = Membership(
        organization_id=org.id,
        user_id=user.id,
        role="ADMIN",
    )
    db.add(membership)

    rounding = payload.rounding_mode if payload.rounding_mode in ("HALF_UP", "HALF_EVEN") else "HALF_UP"
    policy = TolerancePolicy(
        organization_id=org.id,
        version=1,
        is_active=True,
        name="Strict Workspace Policy (INR)",
        amount_rounding_tolerance=payload.amount_rounding_tolerance,
        rounding_mode=rounding,
        require_po_for_clearance=True,
        require_grn_for_clearance=True,
        created_by_user_id=user.id,
    )
    db.add(policy)
    db.commit()

    token = create_access_token(user_id=user.id, email=user.email, active_org_id=org.id)
    settings = get_settings()
    response.set_cookie(
        key="invoiceai_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=settings.access_token_ttl_minutes * 60,
    )
    orgs = _list_user_orgs(db, user.id)
    return AuthResponse(
        access_token=token,
        user=UserProfile(id=user.id, email=user.email, full_name=user.full_name),
        organizations=orgs,
        active_organization_id=org.id,
    )


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    email_norm = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email_norm))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_CREDENTIALS", "message": "Incorrect email or password."},
        )

    orgs = _list_user_orgs(db, user.id)
    if not orgs:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "NO_WORKSPACE", "message": "No active workspace assigned."},
        )

    active_org_id = orgs[0].id
    token = create_access_token(user_id=user.id, email=user.email, active_org_id=active_org_id)
    settings = get_settings()
    response.set_cookie(
        key="invoiceai_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=settings.access_token_ttl_minutes * 60,
    )
    return AuthResponse(
        access_token=token,
        user=UserProfile(id=user.id, email=user.email, full_name=user.full_name),
        organizations=orgs,
        active_organization_id=active_org_id,
    )


@router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie("invoiceai_token")
    return {"ok": True}


@router.get("/me", response_model=AuthResponse)
def get_me(
    ctx: AuthContext = Depends(require_auth_context),
    db: Session = Depends(get_db),
) -> AuthResponse:
    assert ctx.user_id is not None
    orgs = _list_user_orgs(db, ctx.user_id)
    token = create_access_token(
        user_id=ctx.user_id, email=ctx.email, active_org_id=ctx.organization_id
    )
    return AuthResponse(
        access_token=token,
        user=UserProfile(id=ctx.user_id, email=ctx.email, full_name=ctx.full_name),
        organizations=orgs,
        active_organization_id=ctx.organization_id,
    )


@router.post("/workspaces", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
def create_workspace(
    body: dict[str, str],
    ctx: AuthContext = Depends(require_auth_context),
    db: Session = Depends(get_db),
) -> OrganizationOut:
    assert ctx.user_id is not None
    name = (body.get("name") or "").strip()
    if len(name) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_WORKSPACE_NAME", "message": "Workspace name must be at least 2 characters."},
        )
    org = Organization(
        name=name,
        slug=_slugify(name),
        base_currency=(body.get("base_currency") or "INR").upper(),
        timezone="Asia/Kolkata",
        retention_days=365,
        is_sample=False,
    )
    db.add(org)
    db.flush()
    db.add(Membership(organization_id=org.id, user_id=ctx.user_id, role="ADMIN"))
    db.add(
        TolerancePolicy(
            organization_id=org.id,
            version=1,
            is_active=True,
            name="Strict Workspace Policy (INR)",
            rounding_mode=body.get("rounding_mode") or "HALF_UP",
            created_by_user_id=ctx.user_id,
        )
    )
    db.commit()
    return OrganizationOut(
        id=org.id,
        name=org.name,
        slug=org.slug,
        base_currency=org.base_currency,
        timezone=org.timezone,
        retention_days=org.retention_days,
        is_sample=org.is_sample,
        role="ADMIN",
    )

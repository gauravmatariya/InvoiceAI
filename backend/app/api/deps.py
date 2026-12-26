"""Shared FastAPI workspace dependencies supporting authenticated & isolated sample sessions."""

from __future__ import annotations

import uuid

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth import (
    AuthContext,
    _extract_bearer_token,
    require_auth_context,
)
from backend.app.db import apply_tenant_rls_context, get_db
from backend.app.models import Organization


def get_workspace_context(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
    x_organization_id: str | None = Header(default=None),
    x_sample_session: str | None = Header(default=None),
) -> AuthContext:
    """Resolve either an authenticated tenant workspace OR an isolated sample workspace.

    A sample session can NEVER access a non-sample organization.
    """
    token = _extract_bearer_token(request, authorization)
    if token:
        return require_auth_context(
            request=request,
            db=db,
            authorization=authorization,
            x_organization_id=x_organization_id,
        )

    sample_sid = x_sample_session or request.cookies.get("invoiceai_sample_session")
    if sample_sid:
        try:
            uuid.UUID(sample_sid)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "INVALID_SAMPLE_SESSION", "message": "Invalid sample session token."},
            ) from exc

        org = db.scalar(
            select(Organization).where(
                Organization.sample_session_id == sample_sid,
                Organization.is_sample.is_(True),
            )
        )
        if org is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "SAMPLE_SESSION_EXPIRED", "message": "Sample session not found. Start a new sample batch."},
            )
        if x_organization_id and x_organization_id != org.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "FORBIDDEN_WORKSPACE", "message": "Sample session cannot access private workspaces."},
            )
        apply_tenant_rls_context(db, org.id)
        return AuthContext(
            user_id=None,
            email="sample-reviewer@invoiceai.local",
            full_name="Sample Reviewer",
            organization_id=org.id,
            organization=org,
            role="REVIEWER",
            is_sample=True,
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "AUTH_REQUIRED", "message": "Authentication or active sample session required."},
    )


def require_write_workspace(ctx: AuthContext = Depends(get_workspace_context)) -> AuthContext:
    if ctx.role not in ("ADMIN", "REVIEWER"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "INSUFFICIENT_ROLE", "message": "Reviewer or Admin role required."},
        )
    return ctx


def require_admin_workspace(ctx: AuthContext = Depends(get_workspace_context)) -> AuthContext:
    if ctx.is_sample:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "SAMPLE_ADMIN_RESTRICTED", "message": "Sign in to manage private workspace settings and members."},
        )
    if ctx.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ADMIN_REQUIRED", "message": "Admin role required."},
        )
    return ctx

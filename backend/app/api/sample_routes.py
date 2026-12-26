"""Isolated public sample workspace session routes (no login required)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.models import Organization
from backend.app.sample_seed import seed_sample_workspace
from backend.app.schemas import OrganizationOut

router = APIRouter(prefix="/api/sample", tags=["sample"])


@router.post("/session")
def start_or_resume_sample_session(
    request: Request,
    response: Response,
    x_sample_session: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    sid = x_sample_session or request.cookies.get("invoiceai_sample_session")
    try:
        if sid:
            uuid.UUID(sid)
    except ValueError:
        sid = None

    org, batch = seed_sample_workspace(db, session_id=sid)
    assert org.sample_session_id is not None
    settings = get_settings()
    response.set_cookie(
        key="invoiceai_sample_session",
        value=org.sample_session_id,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=settings.sample_session_ttl_hours * 3600,
    )
    return {
        "sample_session_id": org.sample_session_id,
        "batch_id": batch.id,
        "organization": OrganizationOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            base_currency=org.base_currency,
            timezone=org.timezone,
            retention_days=org.retention_days,
            is_sample=True,
            role="REVIEWER",
        ),
        "reset_available": True,
    }


@router.post("/reset")
def reset_sample_session(
    request: Request,
    response: Response,
    x_sample_session: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    sid = x_sample_session or request.cookies.get("invoiceai_sample_session")
    if sid:
        existing = db.scalar(
            select(Organization).where(
                Organization.sample_session_id == sid,
                Organization.is_sample.is_(True),
            )
        )
        if existing is not None:
            db.delete(existing)
            db.commit()

    new_sid = sid
    try:
        if new_sid:
            uuid.UUID(new_sid)
    except ValueError:
        new_sid = None

    org, batch = seed_sample_workspace(db, session_id=new_sid)
    assert org.sample_session_id is not None
    settings = get_settings()
    response.set_cookie(
        key="invoiceai_sample_session",
        value=org.sample_session_id,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=settings.sample_session_ttl_hours * 3600,
    )
    return {
        "sample_session_id": org.sample_session_id,
        "batch_id": batch.id,
        "organization": OrganizationOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            base_currency=org.base_currency,
            timezone=org.timezone,
            retention_days=org.retention_days,
            is_sample=True,
            role="REVIEWER",
        ),
        "reset_available": True,
    }

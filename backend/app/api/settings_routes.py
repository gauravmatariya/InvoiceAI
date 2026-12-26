"""Workspace settings, tolerance policies, membership, and data retention routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_workspace_context, require_admin_workspace
from backend.app.auth import AuthContext
from backend.app.db import get_db
from backend.app.models import (
    AuditEvent,
    Membership,
    ReconciliationBatch,
    SourceFile,
    TolerancePolicy,
    User,
)
from backend.app.schemas import TolerancePolicyOut, TolerancePolicyUpdate
from backend.app.storage import get_storage_provider

router = APIRouter(prefix="/api/settings", tags=["settings"])


class WorkspaceSettingsUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class MemberAddRequest(BaseModel):
    email: str
    role: str = "REVIEWER"


@router.get("")
def get_settings_bundle(
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    policy = db.scalar(
        select(TolerancePolicy)
        .where(
            TolerancePolicy.organization_id == ctx.organization_id,
            TolerancePolicy.is_active.is_(True),
        )
        .order_by(TolerancePolicy.version.desc())
    )
    members = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == ctx.organization_id)
    ).all()

    return {
        "workspace": {
            "id": ctx.organization.id,
            "name": ctx.organization.name,
            "base_currency": ctx.organization.base_currency,
            "timezone": ctx.organization.timezone,
            "retention_days": ctx.organization.retention_days,
            "is_sample": ctx.organization.is_sample,
            "role": ctx.role,
        },
        "active_policy": TolerancePolicyOut(
            id=policy.id,
            version=policy.version,
            is_active=policy.is_active,
            name=policy.name,
            qty_tolerance_pct=policy.qty_tolerance_pct,
            price_tolerance_pct=policy.price_tolerance_pct,
            amount_rounding_tolerance=policy.amount_rounding_tolerance,
            rounding_mode=policy.rounding_mode,
            require_po_for_clearance=policy.require_po_for_clearance,
            require_grn_for_clearance=policy.require_grn_for_clearance,
            created_at=policy.created_at,
        )
        if policy
        else None,
        "members": [
            {
                "id": m.id,
                "user_id": u.id,
                "email": u.email,
                "full_name": u.full_name,
                "role": m.role,
                "created_at": m.created_at,
            }
            for m, u in members
        ],
        "privacy_disclosure": {
            "ocr_processing": "Client-side in browser via Tesseract.js + PDF.js (no scanned image leaves your browser unless uploaded to your private workspace store).",
            "pdf_and_matching": "Server-side deterministic Python processing in your isolated workspace.",
            "llm_default": "Disabled by default. Application runs without paid AI keys.",
            "deletion_policy": f"Source files and workspace records can be purged on demand or automatically after {ctx.organization.retention_days} days.",
        },
    }


@router.put("/policy", response_model=TolerancePolicyOut)
def update_policy(
    payload: TolerancePolicyUpdate,
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> TolerancePolicyOut:
    if not ctx.is_sample and ctx.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ADMIN_REQUIRED", "message": "Only workspace Admins can change tolerance rules."},
        )
    current = db.scalar(
        select(TolerancePolicy)
        .where(
            TolerancePolicy.organization_id == ctx.organization_id,
            TolerancePolicy.is_active.is_(True),
        )
        .order_by(TolerancePolicy.version.desc())
    )
    next_version = (current.version + 1) if current else 1
    if current:
        current.is_active = False

    rounding = payload.rounding_mode if payload.rounding_mode in ("HALF_UP", "HALF_EVEN") else "HALF_UP"
    new_policy = TolerancePolicy(
        organization_id=ctx.organization_id,
        version=next_version,
        is_active=True,
        name=payload.name or f"Policy v{next_version} ({ctx.organization.base_currency})",
        qty_tolerance_pct=payload.qty_tolerance_pct,
        price_tolerance_pct=payload.price_tolerance_pct,
        amount_rounding_tolerance=payload.amount_rounding_tolerance,
        rounding_mode=rounding,
        require_po_for_clearance=payload.require_po_for_clearance,
        require_grn_for_clearance=payload.require_grn_for_clearance,
        created_by_user_id=ctx.user_id,
    )
    db.add(new_policy)
    db.flush()
    db.add(
        AuditEvent(
            organization_id=ctx.organization_id,
            entity_type="TOLERANCE_POLICY",
            entity_id=new_policy.id,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            event_type="POLICY_UPDATED",
            new_value_json={
                "version": new_policy.version,
                "amount_rounding_tolerance": str(new_policy.amount_rounding_tolerance),
                "qty_tolerance_pct": str(new_policy.qty_tolerance_pct),
                "price_tolerance_pct": str(new_policy.price_tolerance_pct),
                "rounding_mode": new_policy.rounding_mode,
            },
            reason="Updated reconciliation tolerance policy",
        )
    )
    db.commit()
    return TolerancePolicyOut(
        id=new_policy.id,
        version=new_policy.version,
        is_active=new_policy.is_active,
        name=new_policy.name,
        qty_tolerance_pct=new_policy.qty_tolerance_pct,
        price_tolerance_pct=new_policy.price_tolerance_pct,
        amount_rounding_tolerance=new_policy.amount_rounding_tolerance,
        rounding_mode=new_policy.rounding_mode,
        require_po_for_clearance=new_policy.require_po_for_clearance,
        require_grn_for_clearance=new_policy.require_grn_for_clearance,
        created_at=new_policy.created_at,
    )


@router.put("/workspace")
def update_workspace_settings(
    payload: WorkspaceSettingsUpdate,
    ctx: AuthContext = Depends(require_admin_workspace),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    if payload.name:
        ctx.organization.name = payload.name.strip()
    if payload.retention_days is not None:
        ctx.organization.retention_days = payload.retention_days
    db.commit()
    return {
        "id": ctx.organization.id,
        "name": ctx.organization.name,
        "retention_days": ctx.organization.retention_days,
    }


@router.post("/members", status_code=status.HTTP_201_CREATED)
def add_member(
    payload: MemberAddRequest,
    ctx: AuthContext = Depends(require_admin_workspace),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    role = payload.role.upper()
    if role not in ("ADMIN", "REVIEWER", "VIEWER"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_ROLE", "message": "Role must be ADMIN, REVIEWER, or VIEWER."},
        )
    target_user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "USER_NOT_FOUND", "message": "User must register an account before being added."},
        )
    existing = db.scalar(
        select(Membership).where(
            Membership.organization_id == ctx.organization_id,
            Membership.user_id == target_user.id,
        )
    )
    if existing is not None:
        existing.role = role
        membership = existing
    else:
        membership = Membership(
            organization_id=ctx.organization_id,
            user_id=target_user.id,
            role=role,
        )
        db.add(membership)
    db.commit()
    return {
        "id": membership.id,
        "user_id": target_user.id,
        "email": target_user.email,
        "full_name": target_user.full_name,
        "role": membership.role,
    }


@router.post("/retention/purge")
def purge_retention_records(
    body: dict[str, object] | None = None,
    ctx: AuthContext = Depends(require_admin_workspace),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """Delete expired (or explicitly targeted batch) stored objects and records per retention policy."""
    storage = get_storage_provider()
    batch_id = str((body or {}).get("batch_id") or "").strip() or None
    override_days = (body or {}).get("older_than_days")
    days = int(str(override_days)) if override_days is not None else ctx.organization.retention_days
    cutoff = datetime.now(UTC) - timedelta(days=days)

    file_stmt = select(SourceFile).where(SourceFile.organization_id == ctx.organization_id)
    if batch_id:
        file_stmt = file_stmt.where(SourceFile.batch_id == batch_id)
    else:
        file_stmt = file_stmt.where(SourceFile.created_at <= cutoff)

    files = db.scalars(file_stmt).all()
    deleted_objects = 0
    for f in files:
        if f.storage_key and not f.storage_key.startswith("sample_fixture://"):
            try:
                storage.delete_object(f.storage_key)
                deleted_objects += 1
            except Exception:
                pass
            f.storage_key = None
            f.file_deleted_at = datetime.now(UTC)

    deleted_batches = 0
    if batch_id:
        batch = db.scalar(
            select(ReconciliationBatch).where(
                ReconciliationBatch.id == batch_id,
                ReconciliationBatch.organization_id == ctx.organization_id,
            )
        )
        if batch:
            db.delete(batch)
            deleted_batches = 1
    else:
        old_batches = db.scalars(
            select(ReconciliationBatch).where(
                ReconciliationBatch.organization_id == ctx.organization_id,
                ReconciliationBatch.created_at <= cutoff,
            )
        ).all()
        for b in old_batches:
            db.delete(b)
            deleted_batches += 1

    db.add(
        AuditEvent(
            organization_id=ctx.organization_id,
            entity_type="RETENTION_PURGE",
            entity_id=batch_id or ctx.organization_id,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            event_type="RETENTION_PURGE_EXECUTED",
            new_value_json={"deleted_objects": deleted_objects, "deleted_batches": deleted_batches},
            reason="Retention purge executed",
        )
    )
    db.commit()
    return {"deleted_objects": deleted_objects, "deleted_batches": deleted_batches}

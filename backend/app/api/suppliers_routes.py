"""Suppliers and approved vendor SKU alias routes."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_workspace_context, require_write_workspace
from backend.app.auth import AuthContext
from backend.app.db import get_db
from backend.app.models import AuditEvent, Supplier, VendorAlias

router = APIRouter(prefix="/api", tags=["suppliers"])


class SupplierCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    gstin: str | None = Field(default=None, max_length=20)
    vendor_code: str | None = Field(default=None, max_length=64)
    default_currency: str = "INR"
    payment_terms_days: int = 30


class AliasCreate(BaseModel):
    supplier_id: str
    alias_sku: str = Field(min_length=1, max_length=120)
    canonical_sku: str = Field(min_length=1, max_length=120)
    alias_description: str | None = None
    source_unit: str = "PCS"
    target_unit: str = "PCS"
    pack_conversion: Decimal = Field(default=Decimal("1.000000"), gt=Decimal("0"))
    status: str = "APPROVED"


def _norm(val: str) -> str:
    return " ".join(val.strip().upper().split())


@router.get("/suppliers")
def list_suppliers(
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    rows = db.scalars(
        select(Supplier)
        .where(Supplier.organization_id == ctx.organization_id)
        .order_by(Supplier.name.asc())
    ).all()
    return [
        {
            "id": s.id,
            "name": s.name,
            "gstin": s.gstin,
            "vendor_code": s.vendor_code,
            "default_currency": s.default_currency,
            "payment_terms_days": s.payment_terms_days,
            "created_at": s.created_at,
        }
        for s in rows
    ]


@router.post("/suppliers", status_code=status.HTTP_201_CREATED)
def create_supplier(
    payload: SupplierCreate,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    norm_name = _norm(payload.name)
    existing = db.scalar(
        select(Supplier).where(
            Supplier.organization_id == ctx.organization_id,
            Supplier.normalized_name == norm_name,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "SUPPLIER_EXISTS", "message": "Supplier already exists in this workspace."},
        )
    sup = Supplier(
        organization_id=ctx.organization_id,
        name=payload.name.strip(),
        normalized_name=norm_name,
        gstin=payload.gstin.strip().upper() if payload.gstin else None,
        vendor_code=payload.vendor_code.strip() if payload.vendor_code else None,
        default_currency=payload.default_currency.upper(),
        payment_terms_days=payload.payment_terms_days,
    )
    db.add(sup)
    db.commit()
    return {
        "id": sup.id,
        "name": sup.name,
        "gstin": sup.gstin,
        "vendor_code": sup.vendor_code,
        "default_currency": sup.default_currency,
        "payment_terms_days": sup.payment_terms_days,
        "created_at": sup.created_at,
    }


@router.get("/aliases")
def list_aliases(
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    rows = db.execute(
        select(VendorAlias, Supplier.name)
        .join(Supplier, Supplier.id == VendorAlias.supplier_id)
        .where(VendorAlias.organization_id == ctx.organization_id)
        .order_by(VendorAlias.created_at.desc())
    ).all()
    return [
        {
            "id": a.id,
            "supplier_id": a.supplier_id,
            "supplier_name": sup_name,
            "alias_sku": a.alias_sku,
            "canonical_sku": a.canonical_sku,
            "alias_description": a.alias_description,
            "source_unit": a.source_unit,
            "target_unit": a.target_unit,
            "pack_conversion": format(a.pack_conversion, "f"),
            "status": a.status,
            "created_at": a.created_at,
        }
        for a, sup_name in rows
    ]


@router.post("/aliases", status_code=status.HTTP_201_CREATED)
def upsert_alias(
    payload: AliasCreate,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    supplier = db.scalar(
        select(Supplier).where(
            Supplier.id == payload.supplier_id,
            Supplier.organization_id == ctx.organization_id,
        )
    )
    if supplier is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "SUPPLIER_NOT_FOUND", "message": "Supplier not found in workspace."},
        )
    norm_alias = _norm(payload.alias_sku)
    norm_canon = _norm(payload.canonical_sku)
    src_unit = _norm(payload.source_unit)
    tgt_unit = _norm(payload.target_unit)
    alias_status = payload.status if payload.status in ("APPROVED", "SUGGESTED", "REJECTED") else "APPROVED"

    existing = db.scalar(
        select(VendorAlias).where(
            VendorAlias.organization_id == ctx.organization_id,
            VendorAlias.supplier_id == supplier.id,
            VendorAlias.normalized_alias_sku == norm_alias,
            VendorAlias.source_unit == src_unit,
        )
    )
    if existing is None:
        existing = VendorAlias(
            organization_id=ctx.organization_id,
            supplier_id=supplier.id,
            alias_sku=payload.alias_sku.strip(),
            normalized_alias_sku=norm_alias,
            canonical_sku=norm_canon,
            alias_description=payload.alias_description,
            source_unit=src_unit,
            target_unit=tgt_unit,
            pack_conversion=payload.pack_conversion,
            status=alias_status,
            approved_by_user_id=ctx.user_id,
            approved_at=datetime.now(UTC) if alias_status == "APPROVED" else None,
        )
        db.add(existing)
    else:
        existing.canonical_sku = norm_canon
        existing.target_unit = tgt_unit
        existing.pack_conversion = payload.pack_conversion
        existing.status = alias_status
        existing.approved_by_user_id = ctx.user_id
        existing.approved_at = datetime.now(UTC) if alias_status == "APPROVED" else None

    db.flush()
    db.add(
        AuditEvent(
            organization_id=ctx.organization_id,
            entity_type="VENDOR_ALIAS",
            entity_id=existing.id,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            event_type="ALIAS_UPSERT",
            new_value_json={
                "alias_sku": existing.alias_sku,
                "canonical_sku": existing.canonical_sku,
                "source_unit": existing.source_unit,
                "target_unit": existing.target_unit,
                "pack_conversion": str(existing.pack_conversion),
                "status": existing.status,
            },
            reason="Vendor SKU alias configured",
        )
    )
    db.commit()
    return {
        "id": existing.id,
        "supplier_id": existing.supplier_id,
        "supplier_name": supplier.name,
        "alias_sku": existing.alias_sku,
        "canonical_sku": existing.canonical_sku,
        "source_unit": existing.source_unit,
        "target_unit": existing.target_unit,
        "pack_conversion": format(existing.pack_conversion, "f"),
        "status": existing.status,
    }


@router.delete("/aliases/{alias_id}")
def delete_alias(
    alias_id: str,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    alias = db.scalar(
        select(VendorAlias).where(
            VendorAlias.id == alias_id,
            VendorAlias.organization_id == ctx.organization_id,
        )
    )
    if alias is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ALIAS_NOT_FOUND", "message": "Alias not found."},
        )
    db.delete(alias)
    db.commit()
    return {"deleted": True}

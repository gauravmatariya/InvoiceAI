"""Overview dashboard metrics and downloadable CSV/fixture templates."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_workspace_context
from backend.app.auth import AuthContext
from backend.app.db import get_db
from backend.app.models import ExceptionCase, Invoice, ReconciliationBatch
from backend.app.schemas import OverviewMetrics

router = APIRouter(prefix="/api", tags=["overview"])

FIXTURES_ROOT = Path(__file__).resolve().parents[3] / "fixtures"
TEMPLATES_DIR = FIXTURES_ROOT / "templates"
FILES_DIR = FIXTURES_ROOT / "files"

REVIEW_STATUSES = {"NEEDS_REVIEW", "IN_REVIEW", "ON_HOLD", "STALE"}

FIELD_DICTIONARY = [
    {"field": "po_number", "required_for": ["PO", "GRN"], "example": "PO-1042", "notes": "Leading zeros preserved (e.g. 0042)."},
    {"field": "invoice_number", "required_for": ["INVOICE"], "example": "MFC/25-26/042", "notes": "Normalized without dropping digits or leading zeros."},
    {"field": "grn_number", "required_for": ["GRN"], "example": "GRN-1042-A", "notes": "Unique goods receipt note identifier."},
    {"field": "supplier_name", "required_for": ["PO", "GRN", "INVOICE"], "example": "Mehta Flow Control Systems Pvt Ltd", "notes": "Matched to workspace vendor directory / GSTIN."},
    {"field": "sku", "required_for": ["PO", "GRN", "INVOICE"], "example": "BRASS-VALVE-25MM", "notes": "Exact SKU or approved supplier alias."},
    {"field": "quantity", "required_for": ["PO", "GRN", "INVOICE"], "example": "100", "notes": "Positive decimal quantity; returns/rejections use event_type."},
    {"field": "unit", "required_for": ["PO", "GRN", "INVOICE"], "example": "PCS", "notes": "PCS, CTN, BOX, KG, MTR, SET. Mismatched units without conversion pause for review."},
    {"field": "unit_price / expected_rate", "required_for": ["PO", "INVOICE"], "example": "500.00", "notes": "Pre-tax unit price in document currency (default INR)."},
    {"field": "event_type", "required_for": ["GRN"], "example": "ACCEPTED", "notes": "ACCEPTED, REJECTED, or RETURNED."},
]


@router.get("/overview", response_model=OverviewMetrics)
def get_overview(
    batch_id: str | None = Query(default=None),
    period: str | None = Query(default=None),
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> OverviewMetrics:
    stmt = (
        select(ExceptionCase, Invoice)
        .join(Invoice, Invoice.id == ExceptionCase.invoice_id)
        .where(ExceptionCase.organization_id == ctx.organization_id)
    )
    if batch_id:
        stmt = stmt.where(ExceptionCase.batch_id == batch_id)
    if period:
        stmt = stmt.join(
            ReconciliationBatch, ReconciliationBatch.id == ExceptionCase.batch_id
        ).where(ReconciliationBatch.period_label == period)

    rows = db.execute(stmt).all()

    unique_count = 0
    needs_review = 0
    matched = 0
    overrides = 0
    known_exposure = Decimal("0.00")
    unknown_count = 0
    reason_counts: dict[str, int] = defaultdict(int)
    reason_amounts: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))

    for case, inv in rows:
        if inv.duplicate_status in ("CONFIRMED_FILE_DUPLICATE", "CONFIRMED_BUSINESS_DUPLICATE") or case.status == "DUPLICATE":
            continue
        unique_count += 1
        if case.status == "MATCHED":
            matched += 1
        elif case.status == "RESOLVED_OVERRIDE":
            overrides += 1
        elif case.status in REVIEW_STATUSES:
            needs_review += 1
            known_exposure += case.known_exposure_amount or Decimal("0.00")
            if case.exposure_unknown:
                unknown_count += 1
            reason = case.primary_reason_code or "OTHER"
            reason_counts[reason] += 1
            reason_amounts[reason] += case.known_exposure_amount or Decimal("0.00")

    breakdown = [
        {
            "reason": k,
            "count": reason_counts[k],
            "amount": f"{reason_amounts[k]:.2f}",
        }
        for k in sorted(reason_counts.keys(), key=lambda r: reason_amounts[r], reverse=True)
    ]

    return OverviewMetrics(
        unique_invoices_processed=unique_count,
        invoices_needing_review=needs_review,
        confirmed_matched_invoices=matched,
        human_override_invoices=overrides,
        known_amount_under_review=known_exposure,
        unknown_exposure_count=unknown_count,
        reason_breakdown=breakdown,
        currency=ctx.organization.base_currency,
    )


@router.get("/templates")
def list_templates() -> dict[str, object]:
    templates = []
    if TEMPLATES_DIR.exists():
        for p in sorted(TEMPLATES_DIR.iterdir()):
            if p.is_file():
                templates.append({"name": p.name, "kind": "template", "size_bytes": p.stat().st_size})
    samples = []
    sample_names = [
        "01_clean_po_1001.pdf",
        "01_clean_grn_1001.csv",
        "01_clean_inv_1001.pdf",
        "02_po_1042.pdf",
        "02_grn_1042_part1.csv",
        "03_grn_1042_part2.csv",
        "02_inv_1042.pdf",
        "04_price_mismatch_inv.pdf",
        "13_tax_arithmetic_inv.pdf",
        "14_weak_scan.png",
        "edge_po_and_grn_workbook.xlsx",
    ]
    if FILES_DIR.exists():
        for name in sample_names:
            p = FILES_DIR / name
            if p.is_file():
                samples.append({"name": p.name, "kind": "synthetic_fixture", "size_bytes": p.stat().st_size})
    return {
        "templates": templates,
        "synthetic_fixtures": samples,
        "field_dictionary": FIELD_DICTIONARY,
    }


@router.get("/templates/download/{filename}")
def download_template(filename: str) -> FileResponse:
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_FILENAME", "message": "Invalid template filename."},
        )
    for folder in (TEMPLATES_DIR, FILES_DIR):
        candidate = folder / filename
        if candidate.is_file():
            return FileResponse(path=str(candidate), filename=filename)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "TEMPLATE_NOT_FOUND", "message": "Requested template or fixture not found."},
    )

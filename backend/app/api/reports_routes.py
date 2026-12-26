"""Filtered CSV export (formula-injection safe) and print-to-PDF summary routes."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_workspace_context
from backend.app.auth import AuthContext
from backend.app.db import get_db
from backend.app.models import DocumentHeader, ExceptionCase, Invoice, PurchaseOrder, Supplier
from backend.app.schemas import _serialize_decimal

router = APIRouter(prefix="/api/reports", tags=["reports"])

IST = ZoneInfo("Asia/Kolkata")


def _safe_csv_text(val: object) -> str:
    if val is None:
        return ""
    text = str(val)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _load_filtered_cases(
    db: Session,
    *,
    organization_id: str,
    q: str | None = None,
    status_filter: str | None = None,
    reason_filter: str | None = None,
    batch_id: str | None = None,
) -> list[tuple[ExceptionCase, Invoice, DocumentHeader, Supplier | None, PurchaseOrder | None]]:
    stmt = (
        select(ExceptionCase, Invoice, DocumentHeader, Supplier, PurchaseOrder)
        .join(Invoice, Invoice.id == ExceptionCase.invoice_id)
        .join(DocumentHeader, DocumentHeader.id == Invoice.source_header_id)
        .outerjoin(Supplier, Supplier.id == Invoice.supplier_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == Invoice.purchase_order_id)
        .where(ExceptionCase.organization_id == organization_id)
        .order_by(ExceptionCase.known_exposure_amount.desc(), ExceptionCase.updated_at.desc())
    )
    if batch_id:
        stmt = stmt.where(ExceptionCase.batch_id == batch_id)
    if status_filter:
        stmt = stmt.where(ExceptionCase.status == status_filter)
    if reason_filter:
        stmt = stmt.where(ExceptionCase.primary_reason_code == reason_filter)

    rows = db.execute(stmt).all()
    if q:
        needle = q.strip().lower()
        filtered = []
        for row in rows:
            case, inv, hdr, sup, po = row
            hay = " ".join(
                [
                    inv.invoice_number_raw or "",
                    sup.name if sup else (hdr.raw_supplier_name or ""),
                    po.po_number_raw if po else (hdr.po_reference_raw or ""),
                    " ".join(str(line.get("sku_raw") or "") for line in (case.line_results_json or [])),
                ]
            ).lower()
            if needle in hay:
                filtered.append(row)
        return filtered  # type: ignore[return-value]
    return rows  # type: ignore[return-value]


@router.get("/export.csv")
def export_csv(
    q: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    reason: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    rows = _load_filtered_cases(
        db,
        organization_id=ctx.organization_id,
        q=q,
        status_filter=status_filter,
        reason_filter=reason,
        batch_id=batch_id,
    )
    now_ist = datetime.now(UTC).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")
    scope = f"Workspace={ctx.organization.name}; Batch={batch_id or 'All'}; Status={status_filter or 'All'}; Reason={reason or 'All'}"

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["# InvoiceAI Exception Report", _safe_csv_text(scope), f"Generated={now_ist}", f"Currency={ctx.organization.base_currency}"])
    writer.writerow(
        [
            "invoice_number",
            "supplier_name",
            "po_number",
            "currency",
            "billed_amount",
            "known_amount_under_review",
            "favourable_variance",
            "exposure_unknown",
            "status",
            "severity",
            "primary_reason",
            "line_variances",
            "source_references",
            "reviewer_notes",
            "updated_at_ist",
        ]
    )

    for case, inv, hdr, sup, po in rows:
        line_summaries = []
        src_refs = []
        for lr in case.line_results_json or []:
            sku = lr.get("sku_raw") or lr.get("sku_norm") or f"Line {lr.get('line_number')}"
            line_summaries.append(
                f"{sku}: billed={lr.get('current_billed_qty')} accepted={lr.get('accepted_qty')} exp={lr.get('line_known_exposure')}"
            )
            inv_src = lr.get("invoice_source") or {}
            if inv_src:
                src_refs.append(
                    f"{inv_src.get('filename') or 'invoice'} p.{inv_src.get('page') or '?'} row.{inv_src.get('row') or '-'}"
                )

        writer.writerow(
            [
                _safe_csv_text(inv.invoice_number_raw or hdr.doc_number_raw or ""),
                _safe_csv_text(sup.name if sup else (hdr.raw_supplier_name or "Unknown")),
                _safe_csv_text(po.po_number_raw if po else (hdr.po_reference_raw or "")),
                _safe_csv_text(hdr.currency or ctx.organization.base_currency),
                _serialize_decimal(case.billed_amount) or "",
                _serialize_decimal(case.known_exposure_amount) or "0.00",
                _serialize_decimal(case.favourable_variance_amount) or "0.00",
                "YES" if case.exposure_unknown else "NO",
                _safe_csv_text(case.status),
                _safe_csv_text(case.severity),
                _safe_csv_text(case.primary_reason_code),
                _safe_csv_text(" | ".join(line_summaries)),
                _safe_csv_text(" | ".join(sorted(set(src_refs)))),
                _safe_csv_text(case.resolution_reason or case.summary_explanation),
                case.updated_at.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
            ]
        )

    buf.seek(0)
    filename = f"invoiceai-report-{datetime.now(IST).strftime('%Y%m%d-%H%M')}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/summary")
def report_summary(
    q: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    reason: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    rows = _load_filtered_cases(
        db,
        organization_id=ctx.organization_id,
        q=q,
        status_filter=status_filter,
        reason_filter=reason,
        batch_id=batch_id,
    )
    now_ist = datetime.now(UTC).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    total_billed = Decimal("0.00")
    total_exposure = Decimal("0.00")
    total_favourable = Decimal("0.00")
    items = []
    for case, inv, hdr, sup, po in rows:
        if inv.duplicate_status not in ("CONFIRMED_FILE_DUPLICATE", "CONFIRMED_BUSINESS_DUPLICATE"):
            if case.billed_amount is not None:
                total_billed += case.billed_amount
            if case.status in ("NEEDS_REVIEW", "IN_REVIEW", "ON_HOLD", "STALE"):
                total_exposure += case.known_exposure_amount or Decimal("0.00")
            total_favourable += case.favourable_variance_amount or Decimal("0.00")
        items.append(
            {
                "case_id": case.id,
                "invoice_number": inv.invoice_number_raw or hdr.doc_number_raw or "Unnumbered",
                "supplier_name": sup.name if sup else (hdr.raw_supplier_name or "Unknown"),
                "po_number": po.po_number_raw if po else (hdr.po_reference_raw or "—"),
                "billed_amount": _serialize_decimal(case.billed_amount),
                "known_exposure_amount": _serialize_decimal(case.known_exposure_amount),
                "exposure_unknown": case.exposure_unknown,
                "status": case.status,
                "primary_reason_code": case.primary_reason_code,
                "summary_explanation": case.summary_explanation,
                "resolution_reason": case.resolution_reason,
                "lines": case.line_results_json,
                "updated_at": case.updated_at.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST"),
            }
        )

    return {
        "workspace_name": ctx.organization.name,
        "currency": ctx.organization.base_currency,
        "generated_at_ist": now_ist,
        "scope": {
            "batch_id": batch_id or "All batches",
            "status": status_filter or "All statuses",
            "reason": reason or "All reasons",
            "search": q or "",
        },
        "definitions": {
            "total_billed": "Sum of grand totals across unique non-duplicate invoices in scope.",
            "known_amount_under_review": "Sum of unsupported quantity exposure plus positive rate discrepancy on supported units for unresolved invoices (excludes unknown-exposure items).",
            "favourable_variance": "Negative rate variance where billed rate is below expected PO rate on supported units (reported separately).",
        },
        "totals": {
            "total_billed": _serialize_decimal(total_billed),
            "known_amount_under_review": _serialize_decimal(total_exposure),
            "favourable_variance": _serialize_decimal(total_favourable),
            "case_count": len(items),
        },
        "items": items,
    }

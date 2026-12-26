"""Exception queue, detail inspection, optimistic-locked actions, attach-receipt, and rerun routes."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.api.deps import get_workspace_context, require_write_workspace
from backend.app.auth import AuthContext
from backend.app.db import get_db
from backend.app.engine.normalizer import (
    normalize_doc_number,
    normalize_sku,
    normalize_unit,
    parse_indian_decimal,
)
from backend.app.engine.reconcile_service import materialize_document_records, run_reconciliation
from backend.app.models import (
    AuditEvent,
    Decision,
    DocumentHeader,
    ExceptionCase,
    ExtractionVersion,
    Invoice,
    MatchRun,
    Membership,
    PurchaseOrder,
    ReceiptEvent,
    SourceFile,
    Supplier,
    User,
)
from backend.app.schemas import (
    CaseActionRequest,
    DecisionOut,
    ExceptionDetailOut,
    ExceptionListItem,
    ReconciledLineResult,
    SourceFileOut,
)
from backend.app.storage import compute_sha256

router = APIRouter(prefix="/api/cases", tags=["cases"])

SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "NONE": 4}
ACTIVE_STATUS_RANK = {
    "STALE": 0,
    "NEEDS_REVIEW": 1,
    "IN_REVIEW": 2,
    "ON_HOLD": 3,
    "DUPLICATE": 4,
    "RESOLVED_OVERRIDE": 5,
    "MATCHED": 6,
}


class AttachReceiptBody(BaseModel):
    grn_number: str = Field(min_length=1, max_length=120)
    po_number: str | None = None
    sku: str | None = None
    quantity: str
    unit: str = "PCS"
    event_type: str = "ACCEPTED"
    event_date: date | None = None
    expected_version: int | None = None


class RerunBody(BaseModel):
    expected_version: int | None = None


def _source_file_to_out(sf: SourceFile) -> SourceFileOut:
    preview_ok = bool(sf.storage_key) and sf.file_deleted_at is None
    return SourceFileOut(
        id=sf.id,
        batch_id=sf.batch_id,
        filename=sf.filename,
        declared_doc_type=sf.declared_doc_type,
        detected_doc_type=sf.detected_doc_type,
        mime_type=sf.mime_type,
        size_bytes=sf.size_bytes,
        sha256_checksum=sf.sha256_checksum,
        status=sf.status,
        error_code=sf.error_code,
        error_message=sf.error_message,
        page_count=sf.page_count,
        extraction_method=sf.extraction_method,
        overall_confidence=float(sf.overall_confidence) if sf.overall_confidence is not None else None,
        file_deleted_at=sf.file_deleted_at,
        created_at=sf.created_at,
        preview_available=preview_ok,
    )


def _build_case_detail(db: Session, case: ExceptionCase) -> ExceptionDetailOut:
    inv = db.get(Invoice, case.invoice_id)
    if inv is None or inv.organization_id != case.organization_id:
        raise HTTPException(status_code=404, detail={"code": "CASE_NOT_FOUND", "message": "Case not found."})

    hdr = db.scalar(
        select(DocumentHeader)
        .options(selectinload(DocumentHeader.lines))
        .where(DocumentHeader.id == inv.source_header_id)
    )
    sup = db.get(Supplier, inv.supplier_id) if inv.supplier_id else None
    po = (
        db.scalar(
            select(PurchaseOrder)
            .options(selectinload(PurchaseOrder.lines))
            .where(PurchaseOrder.id == inv.purchase_order_id)
        )
        if inv.purchase_order_id
        else None
    )
    assigned_user = db.get(User, case.assigned_to_user_id) if case.assigned_to_user_id else None
    run = db.get(MatchRun, case.latest_match_run_id)

    # Gather all related source files: invoice file + matched PO file + related GRN files + line pointer files
    related_sf_ids: list[str] = []
    if hdr:
        related_sf_ids.append(hdr.source_file_id)
    if po and po.source_header_id:
        po_hdr = db.get(DocumentHeader, po.source_header_id)
        if po_hdr and po_hdr.source_file_id not in related_sf_ids:
            related_sf_ids.append(po_hdr.source_file_id)
    if po:
        grn_rows = db.scalars(
            select(ReceiptEvent).where(
                ReceiptEvent.organization_id == case.organization_id,
                ReceiptEvent.purchase_order_id == po.id,
            )
        ).all()
        for gr in grn_rows:
            if gr.source_header_id:
                gr_hdr = db.get(DocumentHeader, gr.source_header_id)
                if gr_hdr and gr_hdr.source_file_id not in related_sf_ids:
                    related_sf_ids.append(gr_hdr.source_file_id)
    for lr in case.line_results_json or []:
        for ptr_key in ("invoice_source", "po_source"):
            ptr = lr.get(ptr_key)
            if isinstance(ptr, dict) and ptr.get("source_file_id"):
                sf_id = str(ptr["source_file_id"])
                if sf_id not in related_sf_ids:
                    related_sf_ids.append(sf_id)
        for ptr in lr.get("grn_sources") or []:
            if isinstance(ptr, dict) and ptr.get("source_file_id"):
                sf_id = str(ptr["source_file_id"])
                if sf_id not in related_sf_ids:
                    related_sf_ids.append(sf_id)

    source_files: list[SourceFileOut] = []
    if related_sf_ids:
        sf_map = {
            sf.id: sf
            for sf in db.scalars(
                select(SourceFile).where(
                    SourceFile.organization_id == case.organization_id,
                    SourceFile.id.in_(related_sf_ids),
                )
            ).all()
        }
        for sf_id in related_sf_ids:
            sf_obj = sf_map.get(sf_id)
            if sf_obj:
                source_files.append(_source_file_to_out(sf_obj))

    decisions = db.scalars(
        select(Decision)
        .where(
            Decision.organization_id == case.organization_id,
            Decision.exception_case_id == case.id,
        )
        .order_by(Decision.created_at.desc())
    ).all()

    audits = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.organization_id == case.organization_id,
            AuditEvent.entity_id == case.id,
        )
        .order_by(AuditEvent.created_at.desc())
    ).all()

    parsed_lines = [ReconciledLineResult.model_validate(lr) for lr in (case.line_results_json or [])]

    return ExceptionDetailOut(
        id=case.id,
        invoice_id=inv.id,
        batch_id=case.batch_id,
        invoice_number=inv.invoice_number_raw or (hdr.doc_number_raw if hdr else None) or "Unnumbered",
        supplier_id=inv.supplier_id,
        supplier_name=sup.name if sup else ((hdr.raw_supplier_name if hdr else None) or "Unknown Supplier"),
        po_number=po.po_number_raw if po else (hdr.po_reference_raw if hdr else None),
        doc_date=hdr.doc_date if hdr else None,
        currency=(hdr.currency if hdr else None) or "INR",
        billed_amount=case.billed_amount,
        known_exposure_amount=case.known_exposure_amount,
        favourable_variance_amount=case.favourable_variance_amount,
        exposure_unknown=case.exposure_unknown,
        primary_reason_code=case.primary_reason_code,
        reason_codes=list(case.reason_codes_json or []),
        status=case.status,
        severity=case.severity,
        is_stale=case.is_stale,
        assigned_to_user_id=case.assigned_to_user_id,
        assigned_to_name=assigned_user.full_name if assigned_user else None,
        version=case.version,
        updated_at=case.updated_at,
        summary_explanation=case.summary_explanation,
        financial_year=inv.financial_year,
        duplicate_status=inv.duplicate_status,
        duplicate_of_invoice_id=inv.duplicate_of_invoice_id,
        unknown_reasons=list(case.unknown_reasons_json or []),
        resolution_reason=case.resolution_reason,
        clarification_draft=case.clarification_draft,
        lines=parsed_lines,
        decisions=[
            DecisionOut(
                id=d.id,
                action=d.action,
                previous_status=d.previous_status,
                new_status=d.new_status,
                actor_label=d.actor_label,
                reason=d.reason,
                match_run_id=d.match_run_id,
                metadata_json=d.metadata_json or {},
                created_at=d.created_at,
            )
            for d in decisions
        ],
        source_files=source_files,
        header_extraction={
            "doc_number_raw": hdr.doc_number_raw if hdr else None,
            "doc_date_raw": hdr.doc_date_raw if hdr else None,
            "doc_date_iso": hdr.doc_date.isoformat() if hdr and hdr.doc_date else None,
            "date_ambiguous": hdr.date_ambiguous if hdr else False,
            "po_reference_raw": hdr.po_reference_raw if hdr else None,
            "raw_supplier_name": hdr.raw_supplier_name if hdr else None,
            "raw_gstin": hdr.raw_gstin if hdr else None,
            "currency": hdr.currency if hdr else "INR",
            "subtotal": str(hdr.subtotal) if hdr and hdr.subtotal is not None else None,
            "discount_amount": str(hdr.discount_amount) if hdr and hdr.discount_amount is not None else None,
            "cgst_amount": str(hdr.cgst_amount) if hdr and hdr.cgst_amount is not None else None,
            "sgst_amount": str(hdr.sgst_amount) if hdr and hdr.sgst_amount is not None else None,
            "igst_amount": str(hdr.igst_amount) if hdr and hdr.igst_amount is not None else None,
            "other_charges": str(hdr.other_charges) if hdr and hdr.other_charges is not None else None,
            "stated_tax_total": str(hdr.stated_tax_total) if hdr and hdr.stated_tax_total is not None else None,
            "grand_total": str(hdr.grand_total) if hdr and hdr.grand_total is not None else None,
            "weak_ocr": hdr.weak_ocr if hdr else False,
        },
        audit_trail=[
            {
                "id": a.id,
                "entity_type": a.entity_type,
                "event_type": a.event_type,
                "actor_label": a.actor_label,
                "reason": a.reason,
                "previous_value_json": a.previous_value_json,
                "new_value_json": a.new_value_json,
                "created_at": a.created_at,
            }
            for a in audits
        ],
        latest_match_run_id=case.latest_match_run_id,
        policy_version=run.policy_version if run else 1,
    )


@router.get("")
def list_cases(
    q: str | None = Query(default=None),
    reason: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    severity: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    min_amount: Decimal | None = Query(default=None),
    max_amount: Decimal | None = Query(default=None),
    assigned_to: str | None = Query(default=None),
    sort_by: str = Query(default="default"),
    sort_dir: str = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    stmt = (
        select(ExceptionCase, Invoice, DocumentHeader, Supplier, PurchaseOrder, User)
        .join(Invoice, Invoice.id == ExceptionCase.invoice_id)
        .join(DocumentHeader, DocumentHeader.id == Invoice.source_header_id)
        .outerjoin(Supplier, Supplier.id == Invoice.supplier_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == Invoice.purchase_order_id)
        .outerjoin(User, User.id == ExceptionCase.assigned_to_user_id)
        .where(ExceptionCase.organization_id == ctx.organization_id)
    )
    if batch_id:
        stmt = stmt.where(ExceptionCase.batch_id == batch_id)
    if status_filter:
        if status_filter == "REVIEW_OPEN":
            stmt = stmt.where(ExceptionCase.status.in_(["NEEDS_REVIEW", "IN_REVIEW", "ON_HOLD", "STALE"]))
        else:
            stmt = stmt.where(ExceptionCase.status == status_filter)
    if severity:
        stmt = stmt.where(ExceptionCase.severity == severity)
    if assigned_to:
        stmt = stmt.where(ExceptionCase.assigned_to_user_id == assigned_to)
    if date_from:
        stmt = stmt.where(DocumentHeader.doc_date >= date_from)
    if date_to:
        stmt = stmt.where(DocumentHeader.doc_date <= date_to)
    if min_amount is not None:
        stmt = stmt.where(ExceptionCase.known_exposure_amount >= min_amount)
    if max_amount is not None:
        stmt = stmt.where(ExceptionCase.known_exposure_amount <= max_amount)

    rows = db.execute(stmt).all()

    filtered = []
    needle = q.strip().lower() if q else ""
    for case, inv, hdr, sup, po, assignee in rows:
        if reason:
            reasons = set(case.reason_codes_json or [])
            if case.primary_reason_code != reason and reason not in reasons:
                continue
        if needle:
            hay = " ".join(
                [
                    inv.invoice_number_raw or "",
                    hdr.doc_number_raw or "",
                    sup.name if sup else (hdr.raw_supplier_name or ""),
                    po.po_number_raw if po else (hdr.po_reference_raw or ""),
                    " ".join(
                        f"{lr.get('sku_raw') or ''} {lr.get('sku_norm') or ''}"
                        for lr in (case.line_results_json or [])
                    ),
                ]
            ).lower()
            if needle not in hay:
                continue

        filtered.append(
            ExceptionListItem(
                id=case.id,
                invoice_id=inv.id,
                batch_id=case.batch_id,
                invoice_number=inv.invoice_number_raw or hdr.doc_number_raw or "Unnumbered",
                supplier_id=inv.supplier_id,
                supplier_name=sup.name if sup else (hdr.raw_supplier_name or "Unknown Supplier"),
                po_number=po.po_number_raw if po else hdr.po_reference_raw,
                doc_date=hdr.doc_date,
                currency=hdr.currency or ctx.organization.base_currency,
                billed_amount=case.billed_amount,
                known_exposure_amount=case.known_exposure_amount,
                favourable_variance_amount=case.favourable_variance_amount,
                exposure_unknown=case.exposure_unknown,
                primary_reason_code=case.primary_reason_code,
                reason_codes=list(case.reason_codes_json or []),
                status=case.status,
                severity=case.severity,
                is_stale=case.is_stale,
                assigned_to_user_id=case.assigned_to_user_id,
                assigned_to_name=assignee.full_name if assignee else None,
                version=case.version,
                updated_at=case.updated_at,
                summary_explanation=case.summary_explanation,
            )
        )

    reverse = sort_dir.lower() != "asc"
    if sort_by == "known_exposure_amount":
        filtered.sort(key=lambda x: x.known_exposure_amount, reverse=reverse)
    elif sort_by == "billed_amount":
        filtered.sort(key=lambda x: x.billed_amount or Decimal("0"), reverse=reverse)
    elif sort_by == "updated_at":
        filtered.sort(key=lambda x: x.updated_at, reverse=reverse)
    elif sort_by == "invoice_number":
        filtered.sort(key=lambda x: x.invoice_number.lower(), reverse=reverse)
    else:
        # Default: unresolved cases first, severity, then highest known exposure
        filtered.sort(
            key=lambda x: (
                ACTIVE_STATUS_RANK.get(x.status, 9),
                SEVERITY_RANK.get(x.severity, 9),
                -float(x.known_exposure_amount),
                -x.updated_at.timestamp(),
            )
        )

    total = len(filtered)
    start = (page - 1) * page_size
    items = filtered[start : start + page_size]

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/{case_id}", response_model=ExceptionDetailOut)
def get_case_detail(
    case_id: str,
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> ExceptionDetailOut:
    case = db.scalar(
        select(ExceptionCase).where(
            ExceptionCase.id == case_id,
            ExceptionCase.organization_id == ctx.organization_id,
        )
    )
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CASE_NOT_FOUND", "message": "Exception case not found in workspace."},
        )
    return _build_case_detail(db, case)


@router.post("/{case_id}/action", response_model=ExceptionDetailOut)
def perform_case_action(
    case_id: str,
    payload: CaseActionRequest,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> ExceptionDetailOut:
    case = db.scalar(
        select(ExceptionCase).where(
            ExceptionCase.id == case_id,
            ExceptionCase.organization_id == ctx.organization_id,
        )
    )
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CASE_NOT_FOUND", "message": "Exception case not found in workspace."},
        )

    if payload.expected_version != case.version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "STALE_EDIT_CONFLICT",
                "message": (
                    f"This case was updated by another reviewer (current version {case.version}, "
                    f"your version {payload.expected_version}). Reload the latest state before saving."
                ),
            },
        )

    action = payload.action.upper().strip()
    prev_status = case.status
    reason = payload.reason.strip()
    meta: dict[str, Any] = {}

    if action == "ASSIGN":
        if payload.assigned_to_user_id:
            member = db.scalar(
                select(Membership).where(
                    Membership.organization_id == ctx.organization_id,
                    Membership.user_id == payload.assigned_to_user_id,
                )
            )
            if member is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "INVALID_ASSIGNEE", "message": "Selected user is not a workspace member."},
                )
        case.assigned_to_user_id = payload.assigned_to_user_id
        if case.status == "NEEDS_REVIEW":
            case.status = "IN_REVIEW"
        meta["assigned_to_user_id"] = payload.assigned_to_user_id
    elif action == "HOLD":
        case.status = "ON_HOLD"
    elif action == "REQUEST_CLARIFICATION":
        if payload.clarification_draft is not None:
            case.clarification_draft = payload.clarification_draft
        case.status = "ON_HOLD"
        meta["clarification_saved"] = True
    elif action == "RESOLVE_OVERRIDE":
        if len(reason) < 3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "REASON_REQUIRED", "message": "A written reason is required to override and resolve an exception."},
            )
        case.status = "RESOLVED_OVERRIDE"
        case.resolution_reason = reason
        case.is_stale = False
    elif action == "REOPEN":
        case.status = "NEEDS_REVIEW"
        case.is_stale = False
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "UNSUPPORTED_ACTION", "message": f"Unsupported action '{action}'."},
        )

    case.version += 1
    case.updated_at = datetime.now(UTC)

    db.add(
        Decision(
            organization_id=ctx.organization_id,
            exception_case_id=case.id,
            match_run_id=case.latest_match_run_id,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            action=action,
            previous_status=prev_status,
            new_status=case.status,
            reason=reason or f"Action {action} recorded",
            metadata_json=meta,
        )
    )
    db.add(
        AuditEvent(
            organization_id=ctx.organization_id,
            entity_type="exception_case",
            entity_id=case.id,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            event_type=f"CASE_{action}",
            previous_value_json={"status": prev_status, "version": payload.expected_version},
            new_value_json={"status": case.status, "version": case.version, **meta},
            reason=reason,
        )
    )
    db.commit()
    return _build_case_detail(db, case)


@router.post("/{case_id}/attach-receipt", response_model=ExceptionDetailOut)
def attach_missing_receipt(
    case_id: str,
    payload: AttachReceiptBody,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> ExceptionDetailOut:
    case = db.scalar(
        select(ExceptionCase).where(
            ExceptionCase.id == case_id,
            ExceptionCase.organization_id == ctx.organization_id,
        )
    )
    if case is None:
        raise HTTPException(status_code=404, detail={"code": "CASE_NOT_FOUND", "message": "Case not found."})

    if payload.expected_version is not None and payload.expected_version != case.version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "STALE_EDIT_CONFLICT", "message": "Case modified concurrently. Reload before attaching receipt."},
        )

    qty, qty_err = parse_indian_decimal(payload.quantity)
    if qty is None or qty <= Decimal("0") or qty_err is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_QUANTITY", "message": "Enter a valid positive receipt quantity."},
        )

    inv = db.get(Invoice, case.invoice_id)
    assert inv is not None
    inv_hdr = db.get(DocumentHeader, inv.source_header_id)
    sup = db.get(Supplier, inv.supplier_id) if inv.supplier_id else None
    po = db.get(PurchaseOrder, inv.purchase_order_id) if inv.purchase_order_id else None

    po_ref_raw = payload.po_number or (po.po_number_raw if po else None) or (inv_hdr.po_reference_raw if inv_hdr else None)
    sku_raw = payload.sku or (
        (case.line_results_json[0].get("matched_po_sku") or case.line_results_json[0].get("sku_norm"))
        if case.line_results_json
        else None
    )
    unit_norm = normalize_unit(payload.unit) or "PCS"
    event_type = payload.event_type.upper().strip()
    if event_type not in ("ACCEPTED", "RETURNED", "REJECTED"):
        event_type = "ACCEPTED"

    grn_payload = {
        "doc_type": "GRN",
        "doc_number_raw": payload.grn_number.strip(),
        "po_reference_raw": po_ref_raw,
        "raw_supplier_name": sup.name if sup else (inv_hdr.raw_supplier_name if inv_hdr else None),
        "raw_gstin": sup.gstin if sup else (inv_hdr.raw_gstin if inv_hdr else None),
        "doc_date_raw": (payload.event_date or date.today()).isoformat(),
        "doc_date_iso": (payload.event_date or date.today()).isoformat(),
        "currency": inv_hdr.currency if inv_hdr else "INR",
        "lines": [
            {
                "line_number": 1,
                "grn_number": payload.grn_number.strip(),
                "po_number": po_ref_raw,
                "supplier_name": sup.name if sup else (inv_hdr.raw_supplier_name if inv_hdr else None),
                "sku_raw": sku_raw,
                "description_raw": f"Manual receipt entry {payload.grn_number.strip()}",
                "quantity": str(qty),
                "unit_raw": unit_norm,
                "event_type": event_type,
                "event_date": (payload.event_date or date.today()).isoformat(),
                "source_row": 1,
                "source_sheet": "Manual Receipt Entry",
            }
        ],
    }
    raw_bytes = json.dumps(grn_payload).encode("utf-8")
    sf = SourceFile(
        organization_id=ctx.organization_id,
        batch_id=inv.batch_id,
        filename=f"{(normalize_doc_number(payload.grn_number) or 'GRN')[:240]}-manual.json",
        declared_doc_type="GRN",
        detected_doc_type="GRN",
        mime_type="application/json",
        size_bytes=len(raw_bytes),
        sha256_checksum=compute_sha256(f"{uuid.uuid4().hex}:".encode() + raw_bytes),
        storage_provider="inline",
        storage_key=None,
        status="EXTRACTED",
        page_count=1,
        extraction_method="manual",
        overall_confidence=Decimal("1.0000"),
        uploaded_by_user_id=ctx.user_id,
    )
    db.add(sf)
    db.flush()

    ev = ExtractionVersion(
        organization_id=ctx.organization_id,
        source_file_id=sf.id,
        version_number=1,
        is_current=True,
        extracted_payload_json=grn_payload,
        edited_by_user_id=ctx.user_id,
        edit_reason=f"Attached missing receipt {payload.grn_number.strip()}",
    )
    db.add(ev)
    db.flush()

    materialize_document_records(
        db,
        ctx.organization_id,
        sf,
        grn_payload,
        extraction_version=ev,
        actor_user_id=ctx.user_id,
        actor_label=ctx.full_name,
        commit=False,
    )
    db.add(
        Decision(
            organization_id=ctx.organization_id,
            exception_case_id=case.id,
            match_run_id=case.latest_match_run_id,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            action="ATTACH_RECEIPT",
            previous_status=case.status,
            new_status=case.status,
            reason=f"Attached {event_type} receipt {payload.grn_number.strip()} ({qty} {unit_norm} for SKU {normalize_sku(sku_raw)})",
            metadata_json={"grn_number": payload.grn_number.strip(), "quantity": str(qty), "unit": unit_norm},
        )
    )
    run_reconciliation(
        db,
        ctx.organization_id,
        invoice_ids=[inv.id],
        actor_user_id=ctx.user_id,
        actor_label=ctx.full_name,
        commit=True,
    )
    db.refresh(case)
    return _build_case_detail(db, case)


@router.post("/{case_id}/rerun", response_model=ExceptionDetailOut)
def rerun_case(
    case_id: str,
    payload: RerunBody | None = None,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> ExceptionDetailOut:
    case = db.scalar(
        select(ExceptionCase).where(
            ExceptionCase.id == case_id,
            ExceptionCase.organization_id == ctx.organization_id,
        )
    )
    if case is None:
        raise HTTPException(status_code=404, detail={"code": "CASE_NOT_FOUND", "message": "Case not found."})
    if payload and payload.expected_version is not None and payload.expected_version != case.version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "STALE_EDIT_CONFLICT", "message": "Case modified concurrently. Reload before rerunning."},
        )

    run_reconciliation(
        db,
        ctx.organization_id,
        invoice_ids=[case.invoice_id],
        actor_user_id=ctx.user_id,
        actor_label=ctx.full_name,
        commit=True,
    )
    db.refresh(case)
    return _build_case_detail(db, case)

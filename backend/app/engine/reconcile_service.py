"""Transactional DB materialization and three-way reconciliation service."""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from backend.app.db import apply_tenant_rls_context
from backend.app.engine.deduplicator import check_workspace_duplicates
from backend.app.engine.matcher import (
    AliasInput,
    InvoiceInput,
    InvoiceLineInput,
    POInput,
    PolicyInput,
    POLineInput,
    PriorAllocationInput,
    ReceiptInput,
    _dec_to_str,
    match_invoice,
)
from backend.app.engine.normalizer import (
    compute_indian_fy,
    extract_sku_attributes,
    normalize_doc_number,
    normalize_gstin,
    normalize_sku,
    normalize_supplier_name,
    normalize_unit,
    parse_date_explicit,
    parse_indian_decimal,
    validate_gstin,
)
from backend.app.models import (
    Allocation,
    AuditEvent,
    Decision,
    DocumentHeader,
    DocumentLine,
    ExceptionCase,
    ExtractionVersion,
    Invoice,
    MatchRun,
    Organization,
    PurchaseOrder,
    PurchaseOrderLine,
    ReceiptEvent,
    ReconciliationBatch,
    SourceFile,
    Supplier,
    TolerancePolicy,
    VendorAlias,
)

ENGINE_VERSION = "1.0.0"

_SQLITE_LOCKS_GUARD = threading.Lock()
_SQLITE_ORG_LOCKS: dict[tuple[str, str], threading.RLock] = {}


def _get_sqlite_lock(db: Session, organization_id: str) -> threading.RLock:
    bind = db.get_bind()
    url_key = str(bind.engine.url) if bind is not None else "default"
    key = (url_key, organization_id)
    with _SQLITE_LOCKS_GUARD:
        lock = _SQLITE_ORG_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _SQLITE_ORG_LOCKS[key] = lock
        return lock


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _is_postgres(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _is_sqlite(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "sqlite"


def _build_source_pointer(
    *,
    source_file: SourceFile | None,
    doc_type: str | None,
    page: int | None = None,
    sheet: str | None = None,
    row: int | None = None,
    bbox: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if source_file is None and page is None and sheet is None and row is None and bbox is None:
        return None
    return {
        "source_file_id": source_file.id if source_file else None,
        "filename": source_file.filename if source_file else None,
        "doc_type": doc_type,
        "page": page,
        "sheet": sheet,
        "row": row,
        "bbox": bbox,
    }


def _supplier_names_compatible(name_a: str | None, name_b: str | None) -> bool:
    na = normalize_supplier_name(name_a)
    nb = normalize_supplier_name(name_b)
    if not na or not nb:
        return True
    if na == nb:
        return True
    stop = {"PVT", "LTD", "LLP", "CO", "INC", "THE", "AND", "OF"}
    ta = {t for t in na.split() if t not in stop}
    tb = {t for t in nb.split() if t not in stop}
    if not ta or not tb:
        return na == nb
    return bool(ta & tb)


def _resolve_or_create_supplier(
    db: Session,
    *,
    organization_id: str,
    raw_name: str | None,
    raw_gstin: str | None,
    currency: str = "INR",
) -> tuple[Supplier | None, bool, str | None]:
    """Match existing supplier safely or create a new one, detecting name/GSTIN conflicts."""
    norm_name = normalize_supplier_name(raw_name)
    norm_gstin = normalize_gstin(raw_gstin)
    valid_gstin = norm_gstin if validate_gstin(norm_gstin) else None

    sup_by_gstin: Supplier | None = None
    if valid_gstin:
        sup_by_gstin = db.scalar(
            select(Supplier).where(
                Supplier.organization_id == organization_id,
                Supplier.gstin == valid_gstin,
            )
        )

    sup_by_name: Supplier | None = None
    if norm_name:
        sup_by_name = db.scalar(
            select(Supplier).where(
                Supplier.organization_id == organization_id,
                Supplier.normalized_name == norm_name,
            )
        )

    if sup_by_gstin is not None and sup_by_name is not None:
        if sup_by_gstin.id != sup_by_name.id:
            return (
                sup_by_name,
                True,
                (
                    f"Conflicting supplier identity: GSTIN '{valid_gstin}' belongs to "
                    f"'{sup_by_gstin.name}', whereas document names '{raw_name}'."
                ),
            )
        return sup_by_gstin, False, None

    if sup_by_gstin is not None:
        if norm_name and not _supplier_names_compatible(sup_by_gstin.name, raw_name):
            return (
                sup_by_gstin,
                True,
                (
                    f"Conflicting supplier name '{raw_name}' for GSTIN '{valid_gstin}' "
                    f"(registered as '{sup_by_gstin.name}')."
                ),
            )
        return sup_by_gstin, False, None

    if sup_by_name is not None:
        if valid_gstin and sup_by_name.gstin and sup_by_name.gstin != valid_gstin:
            return (
                sup_by_name,
                True,
                (
                    f"Conflicting GSTIN '{valid_gstin}' for supplier '{sup_by_name.name}' "
                    f"(registered GSTIN '{sup_by_name.gstin}')."
                ),
            )
        if valid_gstin and not sup_by_name.gstin:
            sup_by_name.gstin = valid_gstin
            db.flush()
        return sup_by_name, False, None

    if not norm_name:
        return None, False, None

    display_name = " ".join(str(raw_name).split()).strip()[:255]
    supplier = Supplier(
        organization_id=organization_id,
        name=display_name,
        normalized_name=norm_name[:255],
        gstin=valid_gstin,
        default_currency=(currency or "INR").upper()[:8],
    )
    try:
        with db.begin_nested():
            db.add(supplier)
            db.flush()
        return supplier, False, None
    except IntegrityError:
        existing = db.scalar(
            select(Supplier).where(
                Supplier.organization_id == organization_id,
                Supplier.normalized_name == norm_name[:255],
            )
        )
        return existing, False, None


def _mark_resolved_cases_stale(
    db: Session,
    *,
    organization_id: str,
    invoices: Sequence[Invoice],
    reason: str,
    actor_user_id: str | None = None,
    actor_label: str = "System",
) -> int:
    """Mark affected RESOLVED_OVERRIDE ExceptionCases as STALE and log Decision + AuditEvent."""
    if not invoices:
        return 0
    inv_ids = [inv.id for inv in invoices]
    cases = db.scalars(
        select(ExceptionCase).where(
            ExceptionCase.organization_id == organization_id,
            ExceptionCase.invoice_id.in_(inv_ids),
            ExceptionCase.status == "RESOLVED_OVERRIDE",
        )
    ).all()
    count = 0
    for case in cases:
        prev_status = case.status
        case.status = "STALE"
        case.is_stale = True
        case.version += 1
        db.add(
            Decision(
                organization_id=organization_id,
                exception_case_id=case.id,
                match_run_id=case.latest_match_run_id,
                actor_user_id=actor_user_id,
                actor_label=actor_label,
                action="MARK_STALE",
                previous_status=prev_status,
                new_status="STALE",
                reason=reason,
                metadata_json={"trigger": "new_document_or_extraction"},
            )
        )
        db.add(
            AuditEvent(
                organization_id=organization_id,
                entity_type="exception_case",
                entity_id=case.id,
                actor_user_id=actor_user_id,
                actor_label=actor_label,
                event_type="CASE_MARKED_STALE",
                previous_value_json={"status": prev_status, "is_stale": False},
                new_value_json={"status": "STALE", "is_stale": True},
                reason=reason,
            )
        )
        count += 1
    if count:
        db.flush()
    return count


def _find_invoices_affected_by_pos(
    db: Session,
    *,
    organization_id: str,
    po_ids: Sequence[str],
    po_numbers_norm: Sequence[str],
) -> list[Invoice]:
    if not po_ids and not po_numbers_norm:
        return []
    matched: dict[str, Invoice] = {}
    if po_ids:
        by_po = db.scalars(
            select(Invoice).where(
                Invoice.organization_id == organization_id,
                Invoice.purchase_order_id.in_(list(po_ids)),
            )
        ).all()
        for inv in by_po:
            matched[inv.id] = inv
    if po_numbers_norm:
        by_ref = db.scalars(
            select(Invoice)
            .join(DocumentHeader, Invoice.source_header_id == DocumentHeader.id)
            .where(
                Invoice.organization_id == organization_id,
                DocumentHeader.organization_id == organization_id,
                DocumentHeader.po_reference_norm.in_(list(po_numbers_norm)),
            )
        ).all()
        for inv in by_ref:
            matched[inv.id] = inv
    return list(matched.values())


def _parse_optional_decimal(payload: dict[str, Any], *keys: str) -> tuple[Decimal | None, bool]:
    """Extract and parse a decimal field; returns (value, parse_failed)."""
    for k in keys:
        if k in payload and payload[k] is not None:
            raw = payload[k]
            if isinstance(raw, str) and not raw.strip():
                return None, False
            val, err = parse_indian_decimal(raw)
            if err is not None:
                return None, True
            return val, False
    return None, False


def materialize_document_records(
    db: Session,
    organization_id: str,
    source_file: SourceFile,
    extraction_payload: dict[str, Any],
    *,
    extraction_version: ExtractionVersion | None = None,
    actor_user_id: str | None = None,
    actor_label: str = "System",
    commit: bool = True,
) -> DocumentHeader:
    """Materialize extracted payload JSON into DocumentHeader/Lines and domain tables."""
    if source_file.organization_id != organization_id:
        raise ValueError("SourceFile does not belong to the specified organization.")

    apply_tenant_rls_context(db, organization_id)

    try:
        # Ensure extraction version exists & is marked current
        if extraction_version is None:
            current_ev = db.scalar(
                select(ExtractionVersion).where(
                    ExtractionVersion.organization_id == organization_id,
                    ExtractionVersion.source_file_id == source_file.id,
                    ExtractionVersion.is_current.is_(True),
                )
            )
            if current_ev is not None and current_ev.extracted_payload_json == extraction_payload:
                extraction_version = current_ev
            else:
                max_ver = (
                    db.scalar(
                        select(func.max(ExtractionVersion.version_number)).where(
                            ExtractionVersion.source_file_id == source_file.id
                        )
                    )
                    or 0
                )
                if max_ver > 0:
                    db.execute(
                        update(ExtractionVersion)
                        .where(
                            ExtractionVersion.source_file_id == source_file.id,
                            ExtractionVersion.is_current.is_(True),
                        )
                        .values(is_current=False)
                    )
                extraction_version = ExtractionVersion(
                    organization_id=organization_id,
                    source_file_id=source_file.id,
                    version_number=max_ver + 1,
                    is_current=True,
                    extracted_payload_json=extraction_payload,
                    edited_by_user_id=actor_user_id,
                    edit_reason=extraction_payload.get("edit_reason"),
                )
                db.add(extraction_version)
                db.flush()

        raw_doc_type = (
            extraction_payload.get("doc_type")
            or source_file.detected_doc_type
            or source_file.declared_doc_type
            or "INVOICE"
        )
        doc_type = str(raw_doc_type).strip().upper()
        if doc_type == "AUTO":
            doc_type = "INVOICE"

        is_cancelled = (
            bool(extraction_payload.get("is_cancelled", False)) or doc_type == "CANCELLED"
        )
        if str(extraction_payload.get("status", "")).strip().upper() == "CANCELLED":
            is_cancelled = True

        source_file.detected_doc_type = doc_type
        if source_file.status in ("UPLOADED", "PROCESSING"):
            source_file.status = "EXTRACTED"

        raw_supplier_name = extraction_payload.get("raw_supplier_name") or extraction_payload.get(
            "supplier_name"
        )
        raw_gstin = (
            extraction_payload.get("raw_gstin")
            or extraction_payload.get("gstin")
            or extraction_payload.get("supplier_gstin")
        )
        currency = str(extraction_payload.get("currency") or "INR").strip().upper()[:8] or "INR"

        supplier, supplier_conflict, _ = _resolve_or_create_supplier(
            db,
            organization_id=organization_id,
            raw_name=raw_supplier_name,
            raw_gstin=raw_gstin,
            currency=currency,
        )

        doc_number_raw = (
            extraction_payload.get("doc_number_raw")
            or extraction_payload.get("doc_number")
            or extraction_payload.get("invoice_number")
            or extraction_payload.get("po_number")
            or extraction_payload.get("grn_number")
        )
        doc_number_raw_str = str(doc_number_raw).strip() if doc_number_raw is not None else None
        doc_number_norm = normalize_doc_number(doc_number_raw_str) or None

        po_ref_raw = (
            extraction_payload.get("po_reference_raw")
            or extraction_payload.get("po_reference")
            or (doc_number_raw_str if doc_type == "PO" else extraction_payload.get("po_number"))
        )
        po_ref_raw_str = str(po_ref_raw).strip() if po_ref_raw is not None else None
        po_ref_norm = normalize_doc_number(po_ref_raw_str) or None

        doc_date_raw = extraction_payload.get("doc_date_raw") or extraction_payload.get("doc_date")
        doc_date_iso = extraction_payload.get("doc_date_iso")
        if doc_date_iso:
            date_res = parse_date_explicit(doc_date_iso)
        else:
            date_res = parse_date_explicit(doc_date_raw)

        explicit_fy = extraction_payload.get("financial_year")
        fy = (
            str(explicit_fy).strip()
            if explicit_fy
            else compute_indian_fy(
                date_res.parsed_date,
                fallback_text=doc_number_raw_str or extraction_payload.get("period_label"),
            )
        )

        subtotal, sub_err = _parse_optional_decimal(extraction_payload, "subtotal")
        discount_amount, _ = _parse_optional_decimal(
            extraction_payload, "discount_amount", "discount"
        )
        cgst_amount, _ = _parse_optional_decimal(extraction_payload, "cgst_amount", "cgst")
        sgst_amount, _ = _parse_optional_decimal(extraction_payload, "sgst_amount", "sgst")
        igst_amount, _ = _parse_optional_decimal(extraction_payload, "igst_amount", "igst")
        other_charges, _ = _parse_optional_decimal(extraction_payload, "other_charges")
        stated_tax_total, tax_err = _parse_optional_decimal(
            extraction_payload, "stated_tax_total", "tax_total", "tax_amount"
        )
        grand_total, grand_err = _parse_optional_decimal(
            extraction_payload, "grand_total", "total_amount"
        )

        weak_ocr_confirmed = bool(extraction_payload.get("weak_ocr_confirmed", False))
        weak_ocr = False if weak_ocr_confirmed else bool(extraction_payload.get("weak_ocr", False))
        if (
            not weak_ocr_confirmed
            and source_file.overall_confidence is not None
            and source_file.overall_confidence < Decimal("0.75")
        ):
            weak_ocr = True
        if sub_err or tax_err or grand_err:
            weak_ocr = True

        # Check if an earlier DocumentHeader exists for this extraction_version (idempotent re-run)
        header = db.scalar(
            select(DocumentHeader).where(
                DocumentHeader.organization_id == organization_id,
                DocumentHeader.extraction_version_id == extraction_version.id,
            )
        )
        if header is None:
            header = DocumentHeader(
                organization_id=organization_id,
                batch_id=source_file.batch_id,
                source_file_id=source_file.id,
                extraction_version_id=extraction_version.id,
                doc_type=doc_type,
                supplier_id=supplier.id if supplier else None,
                raw_supplier_name=raw_supplier_name,
                raw_gstin=normalize_gstin(raw_gstin),
                doc_number_raw=doc_number_raw_str,
                doc_number_norm=doc_number_norm,
                financial_year=fy,
                doc_date=date_res.parsed_date,
                doc_date_raw=str(doc_date_raw) if doc_date_raw is not None else None,
                date_ambiguous=date_res.date_ambiguous,
                po_reference_raw=po_ref_raw_str,
                po_reference_norm=po_ref_norm,
                currency=currency,
                subtotal=subtotal,
                discount_amount=discount_amount,
                cgst_amount=cgst_amount,
                sgst_amount=sgst_amount,
                igst_amount=igst_amount,
                other_charges=other_charges,
                stated_tax_total=stated_tax_total,
                grand_total=grand_total,
                is_cancelled=is_cancelled,
                weak_ocr=weak_ocr,
                source_page=extraction_payload.get("source_page"),
                source_bbox_json=extraction_payload.get("source_bbox_json"),
            )
            db.add(header)
            db.flush()
        else:
            # Update existing header for the same extraction_version safely
            header.doc_type = doc_type
            header.supplier_id = supplier.id if supplier else None
            header.raw_supplier_name = raw_supplier_name
            header.raw_gstin = normalize_gstin(raw_gstin)
            header.doc_number_raw = doc_number_raw_str
            header.doc_number_norm = doc_number_norm
            header.financial_year = fy
            header.doc_date = date_res.parsed_date
            header.doc_date_raw = str(doc_date_raw) if doc_date_raw is not None else None
            header.date_ambiguous = date_res.date_ambiguous
            header.po_reference_raw = po_ref_raw_str
            header.po_reference_norm = po_ref_norm
            header.currency = currency
            header.subtotal = subtotal
            header.discount_amount = discount_amount
            header.cgst_amount = cgst_amount
            header.sgst_amount = sgst_amount
            header.igst_amount = igst_amount
            header.other_charges = other_charges
            header.stated_tax_total = stated_tax_total
            header.grand_total = grand_total
            header.is_cancelled = is_cancelled
            header.weak_ocr = weak_ocr
            db.execute(delete(DocumentLine).where(DocumentLine.header_id == header.id))
            db.flush()

        # Materialize DocumentLines
        raw_lines = extraction_payload.get("lines") or []
        doc_lines: list[DocumentLine] = []
        for idx, line_dict in enumerate(raw_lines, start=1):
            line_num = int(line_dict.get("line_number") or idx)
            sku_raw = line_dict.get("sku_raw") or line_dict.get("sku")
            sku_raw_str = str(sku_raw).strip() if sku_raw is not None else None
            sku_norm_val = normalize_sku(sku_raw_str) or None
            desc_raw = line_dict.get("description_raw") or line_dict.get("description")
            unit_raw = line_dict.get("unit_raw") or line_dict.get("unit")
            unit_raw_str = str(unit_raw).strip() if unit_raw is not None else None
            unit_norm_val = normalize_unit(unit_raw_str) or None

            qty_val, qty_err = _parse_optional_decimal(line_dict, "quantity", "qty")
            price_val, price_err = _parse_optional_decimal(
                line_dict, "unit_price", "expected_rate", "rate"
            )
            disc_val, _ = _parse_optional_decimal(line_dict, "discount_amount", "discount")
            tax_val, _ = _parse_optional_decimal(line_dict, "tax_amount", "tax")
            total_val, total_err = _parse_optional_decimal(line_dict, "line_total", "amount")
            conf_val, _ = _parse_optional_decimal(line_dict, "confidence")

            qty_raw_str = line_dict.get("quantity_raw") or (
                str(line_dict.get("quantity") if "quantity" in line_dict else line_dict.get("qty"))
                if ("quantity" in line_dict or "qty" in line_dict)
                and (line_dict.get("quantity") is not None or line_dict.get("qty") is not None)
                else None
            )
            price_raw_str = line_dict.get("unit_price_raw") or (
                str(
                    line_dict.get("unit_price")
                    if "unit_price" in line_dict
                    else line_dict.get("rate")
                )
                if ("unit_price" in line_dict or "rate" in line_dict)
                and (line_dict.get("unit_price") is not None or line_dict.get("rate") is not None)
                else None
            )

            needs_conf = bool(line_dict.get("needs_confirmation", False))
            if qty_err or price_err or total_err:
                needs_conf = True

            doc_line = DocumentLine(
                organization_id=organization_id,
                header_id=header.id,
                line_number=line_num,
                sku_raw=sku_raw_str,
                sku_norm=sku_norm_val,
                description_raw=str(desc_raw) if desc_raw is not None else None,
                hsn_code=line_dict.get("hsn_code"),
                quantity=qty_val,
                quantity_raw=str(qty_raw_str) if qty_raw_str is not None else None,
                unit_raw=unit_raw_str,
                unit_norm=unit_norm_val,
                unit_price=price_val,
                unit_price_raw=str(price_raw_str) if price_raw_str is not None else None,
                discount_amount=disc_val,
                tax_amount=tax_val,
                line_total=total_val,
                source_page=line_dict.get("source_page"),
                source_row=line_dict.get("source_row"),
                source_sheet=line_dict.get("source_sheet"),
                source_bbox_json=line_dict.get("source_bbox_json"),
                confidence=conf_val,
                needs_confirmation=needs_conf,
                notes=line_dict.get("notes"),
            )
            db.add(doc_line)
            doc_lines.append(doc_line)
        db.flush()

        # Domain record materialization
        if doc_type == "PO":
            _materialize_po_records(
                db,
                organization_id=organization_id,
                header=header,
                raw_lines=raw_lines,
                doc_lines=doc_lines,
                header_supplier=supplier,
                actor_user_id=actor_user_id,
                actor_label=actor_label,
            )
        elif doc_type == "GRN":
            _materialize_grn_records(
                db,
                organization_id=organization_id,
                source_file=source_file,
                header=header,
                raw_lines=raw_lines,
                doc_lines=doc_lines,
                header_supplier=supplier,
                actor_user_id=actor_user_id,
                actor_label=actor_label,
            )
        elif doc_type in ("INVOICE", "CREDIT_NOTE", "RETURN", "CANCELLED"):
            _materialize_invoice_record(
                db,
                organization_id=organization_id,
                source_file=source_file,
                header=header,
                supplier=supplier,
                actor_user_id=actor_user_id,
                actor_label=actor_label,
            )

        if commit:
            db.commit()
        else:
            db.flush()
        return header
    except Exception:
        if commit:
            db.rollback()
        raise


def _materialize_po_records(
    db: Session,
    *,
    organization_id: str,
    header: DocumentHeader,
    raw_lines: list[dict[str, Any]],
    doc_lines: list[DocumentLine],
    header_supplier: Supplier | None,
    actor_user_id: str | None,
    actor_label: str,
) -> None:
    grouped: dict[tuple[str, str | None], list[tuple[dict[str, Any], DocumentLine]]] = defaultdict(
        list
    )
    for raw_l, doc_l in zip(raw_lines, doc_lines, strict=False):
        po_raw = str(
            raw_l.get("po_number") or header.po_reference_raw or header.doc_number_raw or ""
        ).strip()
        po_norm = normalize_doc_number(po_raw)
        if not po_norm:
            continue
        row_sup_name = raw_l.get("supplier_name")
        row_sup_gstin = raw_l.get("gstin") or raw_l.get("supplier_gstin")
        if row_sup_name or row_sup_gstin:
            row_sup, _, _ = _resolve_or_create_supplier(
                db,
                organization_id=organization_id,
                raw_name=row_sup_name,
                raw_gstin=row_sup_gstin,
                currency=header.currency,
            )
            sup_id = row_sup.id if row_sup else None
        else:
            sup_id = header_supplier.id if header_supplier else None
        grouped[(po_norm, sup_id)].append((raw_l, doc_l))

    if not grouped and header.doc_number_norm:
        grouped[(header.doc_number_norm, header_supplier.id if header_supplier else None)] = []

    touched_po_ids: list[str] = []
    touched_po_nums: list[str] = []

    for (po_norm, sup_id), items in grouped.items():
        po_raw_display = (
            str(items[0][0].get("po_number")).strip()
            if items and items[0][0].get("po_number")
            else (header.po_reference_raw or header.doc_number_raw or po_norm)
        )
        existing_po = db.scalar(
            select(PurchaseOrder).where(
                PurchaseOrder.organization_id == organization_id,
                PurchaseOrder.supplier_id == sup_id
                if sup_id is not None
                else PurchaseOrder.supplier_id.is_(None),
                PurchaseOrder.po_number_norm == po_norm,
            )
        )
        if existing_po is None:
            po = PurchaseOrder(
                organization_id=organization_id,
                supplier_id=sup_id,
                source_header_id=header.id,
                po_number_raw=po_raw_display,
                po_number_norm=po_norm,
                financial_year=header.financial_year,
                currency=header.currency,
                status="OPEN",
            )
            db.add(po)
            db.flush()
        else:
            po = existing_po
            po.source_header_id = header.id
            po.po_number_raw = po_raw_display
            po.financial_year = header.financial_year
            po.currency = header.currency

        existing_lines = db.scalars(
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.purchase_order_id == po.id)
            .order_by(PurchaseOrderLine.line_number)
        ).all()
        by_line_num = {pl.line_number: pl for pl in existing_lines}

        for idx, (raw_l, doc_l) in enumerate(items, start=1):
            sku_norm_val = doc_l.sku_norm or normalize_sku(doc_l.description_raw) or f"LINE-{idx}"
            desc_val = doc_l.description_raw or ""
            qty_val = doc_l.quantity if doc_l.quantity is not None else Decimal("0")
            rate_val = doc_l.unit_price if doc_l.unit_price is not None else Decimal("0")
            unit_norm_val = doc_l.unit_norm or "PCS"
            tax_rate_val, _ = _parse_optional_decimal(raw_l, "tax_rate")
            attrs = extract_sku_attributes(f"{sku_norm_val} {desc_val}")

            target_pl = by_line_num.get(doc_l.line_number)
            if target_pl is None:
                target_pl = PurchaseOrderLine(
                    organization_id=organization_id,
                    purchase_order_id=po.id,
                    line_number=doc_l.line_number,
                    sku_norm=sku_norm_val,
                    description=desc_val,
                    attributes_json=attrs,
                    ordered_qty=qty_val,
                    unit_norm=unit_norm_val,
                    expected_rate=rate_val,
                    tax_rate=tax_rate_val,
                    source_page=doc_l.source_page,
                    source_row=doc_l.source_row,
                    source_sheet=doc_l.source_sheet,
                    source_bbox_json=doc_l.source_bbox_json,
                )
                db.add(target_pl)
            else:
                target_pl.sku_norm = sku_norm_val
                target_pl.description = desc_val
                target_pl.attributes_json = attrs
                target_pl.ordered_qty = qty_val
                target_pl.unit_norm = unit_norm_val
                target_pl.expected_rate = rate_val
                target_pl.tax_rate = tax_rate_val
                target_pl.source_page = doc_l.source_page
                target_pl.source_row = doc_l.source_row
                target_pl.source_sheet = doc_l.source_sheet
                target_pl.source_bbox_json = doc_l.source_bbox_json

        db.flush()
        touched_po_ids.append(po.id)
        touched_po_nums.append(po.po_number_norm)

    affected = _find_invoices_affected_by_pos(
        db,
        organization_id=organization_id,
        po_ids=touched_po_ids,
        po_numbers_norm=touched_po_nums,
    )
    _mark_resolved_cases_stale(
        db,
        organization_id=organization_id,
        invoices=affected,
        reason="Updated or newly arrived purchase order affects previously overridden invoice.",
        actor_user_id=actor_user_id,
        actor_label=actor_label,
    )


def _materialize_grn_records(
    db: Session,
    *,
    organization_id: str,
    source_file: SourceFile,
    header: DocumentHeader,
    raw_lines: list[dict[str, Any]],
    doc_lines: list[DocumentLine],
    header_supplier: Supplier | None,
    actor_user_id: str | None,
    actor_label: str,
) -> None:
    # Remove any prior ReceiptEvents emitted from previous versions of this same SourceFile
    prior_header_ids = db.scalars(
        select(DocumentHeader.id).where(
            DocumentHeader.organization_id == organization_id,
            DocumentHeader.source_file_id == source_file.id,
        )
    ).all()
    if prior_header_ids:
        db.execute(
            delete(ReceiptEvent).where(
                ReceiptEvent.organization_id == organization_id,
                ReceiptEvent.source_header_id.in_(prior_header_ids),
            )
        )
        db.flush()

    touched_po_ids: set[str] = set()
    touched_po_nums: set[str] = set()

    for raw_l, doc_l in zip(raw_lines, doc_lines, strict=False):
        grn_raw = str(
            raw_l.get("grn_number")
            or raw_l.get("grn_number_raw")
            or header.doc_number_raw
            or source_file.filename
        ).strip()
        grn_norm = normalize_doc_number(grn_raw) or "GRN"

        po_raw = raw_l.get("po_number") or header.po_reference_raw
        po_norm = normalize_doc_number(str(po_raw)) if po_raw is not None else ""

        row_sup_name = raw_l.get("supplier_name")
        if row_sup_name:
            row_sup, _, _ = _resolve_or_create_supplier(
                db,
                organization_id=organization_id,
                raw_name=row_sup_name,
                raw_gstin=raw_l.get("gstin"),
                currency=header.currency,
            )
            sup_id = row_sup.id if row_sup else None
        else:
            sup_id = header_supplier.id if header_supplier else None

        linked_po: PurchaseOrder | None = None
        linked_po_line: PurchaseOrderLine | None = None
        if po_norm:
            touched_po_nums.add(po_norm)
            po_candidates = db.scalars(
                select(PurchaseOrder).where(
                    PurchaseOrder.organization_id == organization_id,
                    PurchaseOrder.po_number_norm == po_norm,
                )
            ).all()
            if sup_id:
                sup_matches = [p for p in po_candidates if p.supplier_id == sup_id]
                if len(sup_matches) == 1:
                    linked_po = sup_matches[0]
            elif len(po_candidates) == 1:
                linked_po = po_candidates[0]

        if linked_po is not None:
            touched_po_ids.add(linked_po.id)
            if sup_id is None:
                sup_id = linked_po.supplier_id
            if doc_l.sku_norm:
                matching_pls = db.scalars(
                    select(PurchaseOrderLine).where(
                        PurchaseOrderLine.purchase_order_id == linked_po.id,
                        PurchaseOrderLine.sku_norm == doc_l.sku_norm,
                    )
                ).all()
                if len(matching_pls) == 1:
                    linked_po_line = matching_pls[0]

        event_type = str(raw_l.get("event_type") or "ACCEPTED").strip().upper()
        if event_type not in ("ACCEPTED", "RETURNED", "REJECTED"):
            event_type = "ACCEPTED"

        event_date = header.doc_date
        if raw_l.get("event_date"):
            parsed_ev = parse_date_explicit(raw_l.get("event_date"))
            if parsed_ev.parsed_date is not None:
                event_date = parsed_ev.parsed_date

        qty_val = doc_l.quantity if doc_l.quantity is not None else Decimal("0")
        db.add(
            ReceiptEvent(
                organization_id=organization_id,
                purchase_order_id=linked_po.id if linked_po else None,
                purchase_order_line_id=linked_po_line.id if linked_po_line else None,
                supplier_id=sup_id,
                source_header_id=header.id,
                grn_number_raw=grn_raw,
                grn_number_norm=grn_norm,
                sku_norm=doc_l.sku_norm,
                event_type=event_type,
                quantity=qty_val,
                unit_norm=doc_l.unit_norm or "PCS",
                event_date=event_date,
                source_page=doc_l.source_page,
                source_row=doc_l.source_row,
                source_sheet=doc_l.source_sheet,
                source_bbox_json=doc_l.source_bbox_json,
            )
        )

    db.flush()

    affected = _find_invoices_affected_by_pos(
        db,
        organization_id=organization_id,
        po_ids=list(touched_po_ids),
        po_numbers_norm=list(touched_po_nums),
    )
    _mark_resolved_cases_stale(
        db,
        organization_id=organization_id,
        invoices=affected,
        reason="New or updated GRN receipt affects previously overridden invoice.",
        actor_user_id=actor_user_id,
        actor_label=actor_label,
    )


def _materialize_invoice_record(
    db: Session,
    *,
    organization_id: str,
    source_file: SourceFile,
    header: DocumentHeader,
    supplier: Supplier | None,
    actor_user_id: str | None,
    actor_label: str,
) -> None:
    prior_header_ids = db.scalars(
        select(DocumentHeader.id).where(
            DocumentHeader.organization_id == organization_id,
            DocumentHeader.source_file_id == source_file.id,
        )
    ).all()

    existing_invoice: Invoice | None = None
    if prior_header_ids:
        existing_invoice = db.scalar(
            select(Invoice).where(
                Invoice.organization_id == organization_id,
                Invoice.source_header_id.in_(prior_header_ids),
            )
        )

    if existing_invoice is None:
        inv = Invoice(
            organization_id=organization_id,
            batch_id=source_file.batch_id,
            source_header_id=header.id,
            supplier_id=supplier.id if supplier else None,
            invoice_number_raw=header.doc_number_raw,
            invoice_number_norm=header.doc_number_norm,
            financial_year=header.financial_year,
            duplicate_status="UNIQUE",
        )
        db.add(inv)
        db.flush()
    else:
        is_new_version = existing_invoice.source_header_id != header.id
        existing_invoice.source_header_id = header.id
        existing_invoice.supplier_id = supplier.id if supplier else None
        existing_invoice.invoice_number_raw = header.doc_number_raw
        existing_invoice.invoice_number_norm = header.doc_number_norm
        existing_invoice.financial_year = header.financial_year
        db.flush()
        if is_new_version:
            _mark_resolved_cases_stale(
                db,
                organization_id=organization_id,
                invoices=[existing_invoice],
                reason="New extraction version edited or uploaded for this invoice.",
                actor_user_id=actor_user_id,
                actor_label=actor_label,
            )


def _resolve_policy(
    db: Session,
    *,
    organization_id: str,
    batch_id: str | None,
) -> TolerancePolicy:
    if batch_id:
        batch = db.scalar(
            select(ReconciliationBatch).where(
                ReconciliationBatch.id == batch_id,
                ReconciliationBatch.organization_id == organization_id,
            )
        )
        if batch is None:
            raise ValueError("Batch does not exist in this organization.")
        pol = db.get(TolerancePolicy, batch.policy_id)
        if pol is not None and pol.organization_id == organization_id:
            return pol

    pol = db.scalar(
        select(TolerancePolicy)
        .where(
            TolerancePolicy.organization_id == organization_id,
            TolerancePolicy.is_active.is_(True),
        )
        .order_by(TolerancePolicy.version.desc())
    )
    if pol is None:
        pol = db.scalar(
            select(TolerancePolicy)
            .where(TolerancePolicy.organization_id == organization_id)
            .order_by(TolerancePolicy.version.desc())
        )
    if pol is None:
        raise ValueError("No TolerancePolicy configured for this organization.")
    return pol


def _run_reconciliation_locked(
    db: Session,
    organization_id: str,
    *,
    batch_id: str | None = None,
    invoice_ids: Sequence[str] | None = None,
    actor_user_id: str | None = None,
    actor_label: str = "System",
    commit: bool = True,
) -> MatchRun:
    apply_tenant_rls_context(db, organization_id)

    org = db.get(Organization, organization_id)
    if org is None:
        raise ValueError("Organization not found.")

    policy_row = _resolve_policy(db, organization_id=organization_id, batch_id=batch_id)
    policy_input = PolicyInput(
        policy_id=policy_row.id,
        version=policy_row.version,
        qty_tolerance_pct=policy_row.qty_tolerance_pct,
        price_tolerance_pct=policy_row.price_tolerance_pct,
        amount_rounding_tolerance=policy_row.amount_rounding_tolerance,
        rounding_mode=policy_row.rounding_mode,
        require_po_for_clearance=policy_row.require_po_for_clearance,
        require_grn_for_clearance=policy_row.require_grn_for_clearance,
        base_currency=org.base_currency,
    )

    # Lock PO lines and Invoices on PostgreSQL in deterministic ID order to prevent races/deadlocks
    po_line_lock_stmt = (
        select(PurchaseOrderLine)
        .where(PurchaseOrderLine.organization_id == organization_id)
        .order_by(PurchaseOrderLine.id)
    )
    if _is_postgres(db):
        po_line_lock_stmt = po_line_lock_stmt.with_for_update()
    db.scalars(po_line_lock_stmt).all()

    inv_stmt = (
        select(Invoice)
        .where(Invoice.organization_id == organization_id)
        .order_by(Invoice.created_at, Invoice.id)
    )
    if batch_id is not None:
        inv_stmt = inv_stmt.where(Invoice.batch_id == batch_id)
    if invoice_ids is not None:
        requested_ids = list(invoice_ids)
        inv_stmt = inv_stmt.where(Invoice.id.in_(requested_ids))
    if _is_postgres(db):
        inv_stmt = inv_stmt.with_for_update()

    target_invoices = db.scalars(inv_stmt).all()
    if invoice_ids is not None and len(target_invoices) != len(set(invoice_ids)):
        raise ValueError("One or more requested invoices do not belong to this organization.")

    max_run_num = (
        db.scalar(
            select(func.max(MatchRun.run_number)).where(MatchRun.organization_id == organization_id)
        )
        or 0
    )
    match_run = MatchRun(
        organization_id=organization_id,
        batch_id=batch_id,
        run_number=max_run_num + 1,
        policy_id=policy_row.id,
        policy_version=policy_row.version,
        engine_version=ENGINE_VERSION,
        status="RUNNING",
        summary_json={},
    )
    db.add(match_run)
    db.flush()

    # Cross-batch duplicate detection across entire workspace
    dup_results = check_workspace_duplicates(db, organization_id)
    for inv in target_invoices:
        dup = dup_results.get(inv.id)
        if dup is not None:
            inv.duplicate_status = dup.duplicate_status
            inv.duplicate_of_invoice_id = dup.duplicate_of_invoice_id

    target_inv_ids = [inv.id for inv in target_invoices]

    # Deactivate prior active allocations for target invoices before recomputing
    if target_inv_ids:
        db.execute(
            update(Allocation)
            .where(
                Allocation.organization_id == organization_id,
                Allocation.invoice_id.in_(target_inv_ids),
                Allocation.is_active.is_(True),
            )
            .values(is_active=False)
        )
        db.flush()

    # Load all supporting workspace objects strictly scoped to organization_id
    suppliers_by_id = {
        s.id: s
        for s in db.scalars(
            select(Supplier).where(Supplier.organization_id == organization_id)
        ).all()
    }
    source_files_by_id = {
        sf.id: sf
        for sf in db.scalars(
            select(SourceFile).where(SourceFile.organization_id == organization_id)
        ).all()
    }
    headers_by_id = {
        h.id: h
        for h in db.scalars(
            select(DocumentHeader)
            .options(selectinload(DocumentHeader.lines))
            .where(DocumentHeader.organization_id == organization_id)
        ).all()
    }

    po_rows = db.scalars(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.lines))
        .where(PurchaseOrder.organization_id == organization_id)
        .order_by(PurchaseOrder.created_at, PurchaseOrder.id)
    ).all()

    candidate_pos: list[POInput] = []
    for po in po_rows:
        po_sup = suppliers_by_id.get(po.supplier_id) if po.supplier_id else None
        po_hdr = headers_by_id.get(po.source_header_id) if po.source_header_id else None
        po_sf = source_files_by_id.get(po_hdr.source_file_id) if po_hdr else None
        po_line_inputs = [
            POLineInput(
                po_line_id=pl.id,
                purchase_order_id=po.id,
                line_number=pl.line_number,
                sku_norm=pl.sku_norm,
                ordered_qty=pl.ordered_qty,
                expected_rate=pl.expected_rate,
                unit_norm=pl.unit_norm,
                description=pl.description,
                tax_rate=pl.tax_rate,
                attributes=pl.attributes_json or {},
                source=_build_source_pointer(
                    source_file=po_sf,
                    doc_type="PO",
                    page=pl.source_page,
                    sheet=pl.source_sheet,
                    row=pl.source_row,
                    bbox=pl.source_bbox_json,
                ),
            )
            for pl in sorted(po.lines, key=lambda x: x.line_number)
        ]
        candidate_pos.append(
            POInput(
                purchase_order_id=po.id,
                po_number_raw=po.po_number_raw,
                po_number_norm=po.po_number_norm,
                supplier_id=po.supplier_id,
                supplier_name=po_sup.name
                if po_sup
                else (po_hdr.raw_supplier_name if po_hdr else None),
                supplier_gstin=po_sup.gstin if po_sup else (po_hdr.raw_gstin if po_hdr else None),
                currency=po.currency,
                status=po.status,
                financial_year=po.financial_year,
                lines=po_line_inputs,
                source=_build_source_pointer(
                    source_file=po_sf,
                    doc_type="PO",
                    page=po_hdr.source_page if po_hdr else None,
                    bbox=po_hdr.source_bbox_json if po_hdr else None,
                ),
            )
        )

    receipt_rows = db.scalars(
        select(ReceiptEvent).where(ReceiptEvent.organization_id == organization_id)
    ).all()
    receipt_inputs: list[ReceiptInput] = []
    for r in receipt_rows:
        r_hdr = headers_by_id.get(r.source_header_id) if r.source_header_id else None
        r_sf = source_files_by_id.get(r_hdr.source_file_id) if r_hdr else None
        receipt_inputs.append(
            ReceiptInput(
                receipt_id=r.id,
                purchase_order_id=r.purchase_order_id,
                purchase_order_line_id=r.purchase_order_line_id,
                supplier_id=r.supplier_id,
                grn_number_norm=r.grn_number_norm,
                sku_norm=r.sku_norm,
                event_type=r.event_type,
                quantity=r.quantity,
                unit_norm=r.unit_norm,
                event_date=r.event_date,
                source=_build_source_pointer(
                    source_file=r_sf,
                    doc_type="GRN",
                    page=r.source_page,
                    sheet=r.source_sheet,
                    row=r.source_row,
                    bbox=r.source_bbox_json,
                ),
            )
        )

    alias_rows = db.scalars(
        select(VendorAlias).where(
            VendorAlias.organization_id == organization_id,
            VendorAlias.status == "APPROVED",
        )
    ).all()
    alias_inputs = [
        AliasInput(
            alias_id=a.id,
            supplier_id=a.supplier_id,
            alias_sku_norm=a.normalized_alias_sku,
            canonical_sku_norm=a.canonical_sku,
            source_unit=a.source_unit,
            target_unit=a.target_unit,
            pack_conversion=a.pack_conversion,
            status=a.status,
            alias_description=a.alias_description,
        )
        for a in alias_rows
    ]

    # Active prior allocations excluding target_inv_ids
    prior_alloc_stmt = select(Allocation).where(
        Allocation.organization_id == organization_id,
        Allocation.is_active.is_(True),
    )
    if target_inv_ids:
        prior_alloc_stmt = prior_alloc_stmt.where(Allocation.invoice_id.notin_(target_inv_ids))
    prior_alloc_rows = db.scalars(prior_alloc_stmt).all()

    running_prior_allocations: list[PriorAllocationInput] = [
        PriorAllocationInput(
            invoice_id=a.invoice_id,
            invoice_line_id=a.invoice_line_id,
            purchase_order_line_id=a.purchase_order_line_id,
            allocated_qty=a.allocated_qty,
            is_active=a.is_active,
        )
        for a in prior_alloc_rows
    ]

    existing_cases_by_inv: dict[str, ExceptionCase] = {}
    if target_inv_ids:
        for ec in db.scalars(
            select(ExceptionCase).where(
                ExceptionCase.organization_id == organization_id,
                ExceptionCase.invoice_id.in_(target_inv_ids),
            )
        ).all():
            existing_cases_by_inv[ec.invoice_id] = ec

    matched_count = 0
    needs_review_count = 0
    duplicate_count = 0
    unknown_exposure_count = 0
    total_known_exposure = Decimal("0.00")
    total_favourable_variance = Decimal("0.00")

    for inv in target_invoices:
        hdr = headers_by_id[inv.source_header_id]
        sf = source_files_by_id.get(hdr.source_file_id)
        sup = suppliers_by_id.get(inv.supplier_id) if inv.supplier_id else None

        # Detect supplier name / GSTIN conflict between extracted header and Supplier master
        sup_conflict = False
        sup_conflict_reason: str | None = None
        hdr_gstin = normalize_gstin(hdr.raw_gstin)
        if sup is not None:
            if hdr_gstin and sup.gstin and validate_gstin(hdr_gstin) and hdr_gstin != sup.gstin:
                sup_conflict = True
                sup_conflict_reason = (
                    f"Document GSTIN '{hdr_gstin}' conflicts with supplier GSTIN '{sup.gstin}'."
                )
            elif hdr_gstin and validate_gstin(hdr_gstin):
                gstin_owner = next(
                    (
                        other_s
                        for other_s in suppliers_by_id.values()
                        if other_s.id != sup.id and other_s.gstin == hdr_gstin
                    ),
                    None,
                )
                if gstin_owner is not None:
                    sup_conflict = True
                    sup_conflict_reason = (
                        f"Document GSTIN '{hdr_gstin}' belongs to '{gstin_owner.name}', "
                        f"conflicting with '{sup.name}'."
                    )
            if (
                not sup_conflict
                and hdr.raw_supplier_name
                and not _supplier_names_compatible(sup.name, hdr.raw_supplier_name)
            ):
                sup_conflict = True
                sup_conflict_reason = (
                    f"Document supplier name '{hdr.raw_supplier_name}' conflicts with "
                    f"registered supplier '{sup.name}'."
                )

        inv_lines = [
            InvoiceLineInput(
                invoice_line_id=dl.id,
                line_number=dl.line_number,
                sku_raw=dl.sku_raw,
                sku_norm=dl.sku_norm,
                description_raw=dl.description_raw,
                quantity=dl.quantity,
                unit_raw=dl.unit_raw,
                unit_norm=dl.unit_norm,
                unit_price=dl.unit_price,
                discount_amount=dl.discount_amount,
                tax_amount=dl.tax_amount,
                line_total=dl.line_total,
                needs_confirmation=dl.needs_confirmation,
                confidence=dl.confidence,
                source=_build_source_pointer(
                    source_file=sf,
                    doc_type=hdr.doc_type,
                    page=dl.source_page or hdr.source_page,
                    sheet=dl.source_sheet,
                    row=dl.source_row,
                    bbox=dl.source_bbox_json,
                ),
            )
            for dl in sorted(hdr.lines, key=lambda x: x.line_number)
        ]

        inv_input = InvoiceInput(
            invoice_id=inv.id,
            organization_id=organization_id,
            batch_id=inv.batch_id,
            doc_type=hdr.doc_type,
            supplier_id=inv.supplier_id,
            supplier_name=sup.name if sup else hdr.raw_supplier_name,
            supplier_gstin=hdr.raw_gstin or (sup.gstin if sup else None),
            invoice_number_raw=hdr.doc_number_raw,
            invoice_number_norm=inv.invoice_number_norm or hdr.doc_number_norm,
            po_reference_raw=hdr.po_reference_raw,
            po_reference_norm=hdr.po_reference_norm,
            financial_year=inv.financial_year or hdr.financial_year,
            doc_date=hdr.doc_date,
            doc_date_raw=hdr.doc_date_raw,
            date_ambiguous=hdr.date_ambiguous,
            currency=hdr.currency,
            subtotal=hdr.subtotal,
            discount_amount=hdr.discount_amount,
            cgst_amount=hdr.cgst_amount,
            sgst_amount=hdr.sgst_amount,
            igst_amount=hdr.igst_amount,
            other_charges=hdr.other_charges,
            stated_tax_total=hdr.stated_tax_total,
            grand_total=hdr.grand_total,
            is_cancelled=hdr.is_cancelled,
            weak_ocr=hdr.weak_ocr,
            supplier_conflict=sup_conflict,
            supplier_conflict_reason=sup_conflict_reason,
            duplicate_status=inv.duplicate_status,
            duplicate_of_invoice_id=inv.duplicate_of_invoice_id,
            lines=inv_lines,
            source=_build_source_pointer(
                source_file=sf,
                doc_type=hdr.doc_type,
                page=hdr.source_page,
                bbox=hdr.source_bbox_json,
            ),
        )

        match_out = match_invoice(
            invoice=inv_input,
            candidate_pos=candidate_pos,
            receipts=receipt_inputs,
            aliases=alias_inputs,
            prior_allocations=running_prior_allocations,
            policy=policy_input,
        )

        inv.purchase_order_id = match_out.matched_po_id

        for inv_line_id, po_line_id, alloc_qty, alloc_kind in match_out.allocations_to_create:
            alloc = Allocation(
                organization_id=organization_id,
                match_run_id=match_run.id,
                invoice_id=inv.id,
                invoice_line_id=inv_line_id,
                purchase_order_line_id=po_line_id,
                allocated_qty=alloc_qty,
                allocation_kind=alloc_kind,
                is_active=True,
            )
            db.add(alloc)
            running_prior_allocations.append(
                PriorAllocationInput(
                    invoice_id=inv.id,
                    invoice_line_id=inv_line_id,
                    purchase_order_line_id=po_line_id,
                    allocated_qty=alloc_qty,
                    is_active=True,
                )
            )

        line_results_json = [lr.to_schema_dict() for lr in match_out.line_results]
        existing_case = existing_cases_by_inv.get(inv.id)

        if existing_case is None:
            case = ExceptionCase(
                organization_id=organization_id,
                batch_id=inv.batch_id,
                invoice_id=inv.id,
                latest_match_run_id=match_run.id,
                status=match_out.status,
                severity=match_out.severity,
                primary_reason_code=match_out.primary_reason_code,
                reason_codes_json=match_out.reason_codes,
                billed_amount=match_out.billed_amount,
                known_exposure_amount=match_out.known_exposure_amount,
                favourable_variance_amount=match_out.favourable_variance_amount,
                exposure_unknown=match_out.exposure_unknown,
                unknown_reasons_json=match_out.unknown_reasons,
                line_results_json=line_results_json,
                summary_explanation=match_out.summary_explanation,
                version=1,
                is_stale=False,
            )
            db.add(case)
            db.flush()
            db.add(
                Decision(
                    organization_id=organization_id,
                    exception_case_id=case.id,
                    match_run_id=match_run.id,
                    actor_user_id=actor_user_id,
                    actor_label=actor_label,
                    action="RECONCILED",
                    previous_status=None,
                    new_status=match_out.status,
                    reason=match_out.summary_explanation,
                    metadata_json={
                        "reason_codes": match_out.reason_codes,
                        "known_exposure_amount": _dec_to_str(match_out.known_exposure_amount),
                    },
                )
            )
            db.add(
                AuditEvent(
                    organization_id=organization_id,
                    entity_type="exception_case",
                    entity_id=case.id,
                    actor_user_id=actor_user_id,
                    actor_label=actor_label,
                    event_type="CASE_CREATED",
                    previous_value_json=None,
                    new_value_json={
                        "status": match_out.status,
                        "known_exposure_amount": _dec_to_str(match_out.known_exposure_amount),
                        "reason_codes": match_out.reason_codes,
                    },
                    reason=match_out.summary_explanation,
                )
            )
        else:
            prev_status = existing_case.status
            prev_exposure = existing_case.known_exposure_amount
            prev_reasons = list(existing_case.reason_codes_json or [])
            prev_unknown = existing_case.exposure_unknown
            prev_run = db.get(MatchRun, existing_case.latest_match_run_id)
            policy_changed = prev_run is not None and prev_run.policy_id != policy_row.id

            outcome_changed = (
                prev_exposure != match_out.known_exposure_amount
                or prev_reasons != match_out.reason_codes
                or prev_unknown != match_out.exposure_unknown
                or policy_changed
                or existing_case.line_results_json != line_results_json
            )

            existing_case.latest_match_run_id = match_run.id
            existing_case.batch_id = inv.batch_id

            if prev_status == "RESOLVED_OVERRIDE":
                if outcome_changed:
                    existing_case.status = "STALE"
                    existing_case.is_stale = True
                    existing_case.severity = match_out.severity
                    existing_case.primary_reason_code = match_out.primary_reason_code
                    existing_case.reason_codes_json = match_out.reason_codes
                    existing_case.billed_amount = match_out.billed_amount
                    existing_case.known_exposure_amount = match_out.known_exposure_amount
                    existing_case.favourable_variance_amount = match_out.favourable_variance_amount
                    existing_case.exposure_unknown = match_out.exposure_unknown
                    existing_case.unknown_reasons_json = match_out.unknown_reasons
                    existing_case.line_results_json = line_results_json
                    existing_case.summary_explanation = match_out.summary_explanation
                    existing_case.version += 1

                    stale_reason = (
                        "Reconciliation inputs or policy changed after previous "
                        "override resolution."
                    )
                    db.add(
                        Decision(
                            organization_id=organization_id,
                            exception_case_id=existing_case.id,
                            match_run_id=match_run.id,
                            actor_user_id=actor_user_id,
                            actor_label=actor_label,
                            action="MARK_STALE",
                            previous_status=prev_status,
                            new_status="STALE",
                            reason=stale_reason,
                            metadata_json={
                                "previous_known_exposure": _dec_to_str(prev_exposure),
                                "new_known_exposure": _dec_to_str(match_out.known_exposure_amount),
                                "new_reason_codes": match_out.reason_codes,
                            },
                        )
                    )
                    db.add(
                        AuditEvent(
                            organization_id=organization_id,
                            entity_type="exception_case",
                            entity_id=existing_case.id,
                            actor_user_id=actor_user_id,
                            actor_label=actor_label,
                            event_type="CASE_MARKED_STALE",
                            previous_value_json={
                                "status": prev_status,
                                "known_exposure_amount": _dec_to_str(prev_exposure),
                                "reason_codes": prev_reasons,
                            },
                            new_value_json={
                                "status": "STALE",
                                "known_exposure_amount": _dec_to_str(
                                    match_out.known_exposure_amount
                                ),
                                "reason_codes": match_out.reason_codes,
                            },
                            reason=stale_reason,
                        )
                    )
            else:
                if prev_status in ("IN_REVIEW", "ON_HOLD") and match_out.status == "NEEDS_REVIEW":
                    target_status = prev_status
                else:
                    target_status = match_out.status

                status_changed = prev_status != target_status
                if status_changed or outcome_changed or existing_case.is_stale:
                    existing_case.status = target_status
                    existing_case.is_stale = False
                    existing_case.severity = match_out.severity
                    existing_case.primary_reason_code = match_out.primary_reason_code
                    existing_case.reason_codes_json = match_out.reason_codes
                    existing_case.billed_amount = match_out.billed_amount
                    existing_case.known_exposure_amount = match_out.known_exposure_amount
                    existing_case.favourable_variance_amount = match_out.favourable_variance_amount
                    existing_case.exposure_unknown = match_out.exposure_unknown
                    existing_case.unknown_reasons_json = match_out.unknown_reasons
                    existing_case.line_results_json = line_results_json
                    existing_case.summary_explanation = match_out.summary_explanation
                    existing_case.version += 1

                    db.add(
                        Decision(
                            organization_id=organization_id,
                            exception_case_id=existing_case.id,
                            match_run_id=match_run.id,
                            actor_user_id=actor_user_id,
                            actor_label=actor_label,
                            action="RECONCILED",
                            previous_status=prev_status,
                            new_status=target_status,
                            reason=match_out.summary_explanation,
                            metadata_json={
                                "reason_codes": match_out.reason_codes,
                                "known_exposure_amount": _dec_to_str(
                                    match_out.known_exposure_amount
                                ),
                            },
                        )
                    )
                    db.add(
                        AuditEvent(
                            organization_id=organization_id,
                            entity_type="exception_case",
                            entity_id=existing_case.id,
                            actor_user_id=actor_user_id,
                            actor_label=actor_label,
                            event_type="CASE_UPDATED",
                            previous_value_json={
                                "status": prev_status,
                                "known_exposure_amount": _dec_to_str(prev_exposure),
                                "reason_codes": prev_reasons,
                            },
                            new_value_json={
                                "status": target_status,
                                "known_exposure_amount": _dec_to_str(
                                    match_out.known_exposure_amount
                                ),
                                "reason_codes": match_out.reason_codes,
                            },
                            reason=match_out.summary_explanation,
                        )
                    )

        if match_out.status == "MATCHED":
            matched_count += 1
        elif match_out.status == "DUPLICATE":
            duplicate_count += 1
        else:
            needs_review_count += 1

        if match_out.exposure_unknown:
            unknown_exposure_count += 1
        total_known_exposure += match_out.known_exposure_amount
        total_favourable_variance += match_out.favourable_variance_amount

    db.flush()

    # Post-flush PO capacity invariant verification (guards against over-allocation)
    if target_inv_ids:
        touched_po_line_ids = {
            row[0]
            for row in db.execute(
                select(Allocation.purchase_order_line_id).where(
                    Allocation.match_run_id == match_run.id
                )
            ).all()
        }
        if touched_po_line_ids:
            po_lines_map = {
                pl.id: pl
                for pl in db.scalars(
                    select(PurchaseOrderLine).where(
                        PurchaseOrderLine.organization_id == organization_id,
                        PurchaseOrderLine.id.in_(list(touched_po_line_ids)),
                    )
                ).all()
            }
            totals_by_po_line = db.execute(
                select(Allocation.purchase_order_line_id, func.sum(Allocation.allocated_qty))
                .where(
                    Allocation.organization_id == organization_id,
                    Allocation.purchase_order_line_id.in_(list(touched_po_line_ids)),
                    Allocation.is_active.is_(True),
                )
                .group_by(Allocation.purchase_order_line_id)
            ).all()
            for pl_id, total_alloc in totals_by_po_line:
                pl = po_lines_map.get(pl_id)
                if pl is not None and total_alloc is not None and total_alloc > pl.ordered_qty:
                    raise RuntimeError(
                        f"Capacity invariant violated on PO line '{pl.id}': "
                        f"allocated {total_alloc} exceeds ordered {pl.ordered_qty}."
                    )

    match_run.status = "COMPLETED"
    match_run.completed_at = _utcnow()
    match_run.summary_json = {
        "invoices_processed": len(target_invoices),
        "matched_count": matched_count,
        "needs_review_count": needs_review_count,
        "duplicate_count": duplicate_count,
        "unknown_exposure_count": unknown_exposure_count,
        "total_known_exposure": _dec_to_str(total_known_exposure) or "0.00",
        "total_favourable_variance": _dec_to_str(total_favourable_variance) or "0.00",
        "currency": org.base_currency,
    }

    if commit:
        db.commit()
    else:
        db.flush()
    return match_run


def run_reconciliation(
    db: Session,
    organization_id: str,
    *,
    batch_id: str | None = None,
    invoice_ids: Sequence[str] | None = None,
    actor_user_id: str | None = None,
    actor_label: str = "System",
    commit: bool = True,
) -> MatchRun:
    """Execute transactional three-way reconciliation with concurrency locks and audit logging."""
    if _is_sqlite(db):
        lock = _get_sqlite_lock(db, organization_id)
        with lock:
            try:
                return _run_reconciliation_locked(
                    db,
                    organization_id,
                    batch_id=batch_id,
                    invoice_ids=invoice_ids,
                    actor_user_id=actor_user_id,
                    actor_label=actor_label,
                    commit=commit,
                )
            except Exception:
                if commit:
                    db.rollback()
                raise
    else:
        try:
            return _run_reconciliation_locked(
                db,
                organization_id,
                batch_id=batch_id,
                invoice_ids=invoice_ids,
                actor_user_id=actor_user_id,
                actor_label=actor_label,
                commit=commit,
            )
        except Exception:
            if commit:
                db.rollback()
            raise

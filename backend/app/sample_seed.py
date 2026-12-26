"""Isolated fictional sample workspace seeder running through the real extraction and matching engine."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.engine.reconcile_service import materialize_document_records, run_reconciliation
from backend.app.extraction.pdf_extractor import extract_pdf_layout
from backend.app.extraction.spreadsheet_extractor import (
    inspect_spreadsheet,
    parse_mapped_spreadsheet,
)
from backend.app.models import (
    Organization,
    ReconciliationBatch,
    SourceFile,
    Supplier,
    TolerancePolicy,
    VendorAlias,
)
from backend.app.storage import compute_sha256

FIXTURES_FILES_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "files"


def _add_fixture_file(
    db: Session,
    *,
    org_id: str,
    batch_id: str,
    filename: str,
    declared_doc_type: str,
    mime_type: str,
) -> SourceFile:
    path = FIXTURES_FILES_DIR / filename
    content = path.read_bytes()
    sf = SourceFile(
        organization_id=org_id,
        batch_id=batch_id,
        filename=filename,
        declared_doc_type=declared_doc_type,
        detected_doc_type=declared_doc_type,
        mime_type=mime_type,
        size_bytes=len(content),
        sha256_checksum=compute_sha256(content),
        storage_provider="sample_fixture",
        storage_key=f"sample_fixture://{filename}",
        status="EXTRACTED",
        page_count=1,
        extraction_method="pdf_text" if filename.endswith(".pdf") else "csv",
    )
    db.add(sf)
    db.flush()

    if filename.endswith(".pdf"):
        payload = extract_pdf_layout(content, declared_doc_type=declared_doc_type)
    else:
        info = inspect_spreadsheet(filename, content)
        docs = parse_mapped_spreadsheet(
            filename,
            content,
            sheet_name=str(info.get("selected_sheet") or "CSV"),
            header_row=int(info.get("suggested_header_row") or 1),
            doc_type=declared_doc_type,
            column_map=dict(info.get("column_map") or {}),
        )
        payload = docs[0]

    materialize_document_records(
        db,
        org_id,
        sf,
        payload,
        actor_label="Sample Batch Seeder",
        commit=False,
    )
    return sf


def _add_synthetic_inline_doc(
    db: Session,
    *,
    org_id: str,
    batch_id: str,
    filename: str,
    doc_type: str,
    payload: dict[str, object],
) -> SourceFile:
    raw = json.dumps(payload).encode("utf-8")
    sf = SourceFile(
        organization_id=org_id,
        batch_id=batch_id,
        filename=filename,
        declared_doc_type=doc_type,
        detected_doc_type=doc_type,
        mime_type="application/json",
        size_bytes=len(raw),
        sha256_checksum=compute_sha256(raw),
        storage_provider="inline",
        storage_key=None,
        status="EXTRACTED",
        page_count=1,
        extraction_method="structured",
    )
    db.add(sf)
    db.flush()
    materialize_document_records(
        db,
        org_id,
        sf,
        payload,
        actor_label="Sample Batch Seeder",
        commit=False,
    )
    return sf


def seed_sample_workspace(db: Session, session_id: str | None = None) -> tuple[Organization, ReconciliationBatch]:
    """Create (or fetch) an isolated sample Organization and run real reconciliation."""
    sid = session_id or str(uuid.uuid4())
    existing = db.scalar(
        select(Organization).where(
            Organization.sample_session_id == sid,
            Organization.is_sample.is_(True),
        )
    )
    if existing is not None:
        batch = db.scalar(
            select(ReconciliationBatch)
            .where(ReconciliationBatch.organization_id == existing.id)
            .order_by(ReconciliationBatch.created_at.desc())
        )
        if batch is not None:
            return existing, batch

    org = Organization(
        name="Kiran Engineering (Sample Batch)",
        slug=f"sample-{sid[:12]}",
        base_currency="INR",
        timezone="Asia/Kolkata",
        retention_days=30,
        is_sample=True,
        sample_session_id=sid,
    )
    db.add(org)
    db.flush()

    policy = TolerancePolicy(
        organization_id=org.id,
        version=1,
        is_active=True,
        name="Strict Default (INR, ₹0.00 tolerance)",
        amount_rounding_tolerance=Decimal("0.0000"),
        rounding_mode="HALF_UP",
        require_po_for_clearance=True,
        require_grn_for_clearance=True,
    )
    db.add(policy)
    db.flush()

    batch = ReconciliationBatch(
        organization_id=org.id,
        title="Sample Nov 2025 AP Batch (Fictional INR Data)",
        period_label="FY 2025-26",
        status="COMPLETED",
        policy_id=policy.id,
        is_sample=True,
    )
    db.add(batch)
    db.flush()

    # 1. Clean Match: PO-1001, GRN-1001, APF/25-26/001 (real PDF + CSV fixtures)
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="01_clean_po_1001.pdf", declared_doc_type="PO", mime_type="application/pdf"
    )
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="01_clean_grn_1001.csv", declared_doc_type="GRN", mime_type="text/csv"
    )
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="01_clean_inv_1001.pdf", declared_doc_type="INVOICE", mime_type="application/pdf"
    )

    # 2. Partial Delivery PO-1042: 100 ordered, 80 accepted, 100 billed @ ₹500 = ₹10,000 review
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="02_po_1042.pdf", declared_doc_type="PO", mime_type="application/pdf"
    )
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="02_grn_1042_part1.csv", declared_doc_type="GRN", mime_type="text/csv"
    )
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="02_inv_1042.pdf", declared_doc_type="INVOICE", mime_type="application/pdf"
    )

    # 3. Price mismatch PO-1004 (PO @ 500, GRN 100, Invoice @ 520 = ₹2,000 exposure)
    _add_synthetic_inline_doc(
        db,
        org_id=org.id,
        batch_id=batch.id,
        filename="po_1004_seed.json",
        doc_type="PO",
        payload={
            "doc_type": "PO",
            "doc_number_raw": "PO-1004",
            "po_reference_raw": "PO-1004",
            "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
            "raw_gstin": "27AABCA1001F1Z2",
            "doc_date_iso": "2025-11-02",
            "currency": "INR",
            "lines": [
                {
                    "line_number": 1,
                    "po_number": "PO-1004",
                    "sku_raw": "SS-NUT-M10-316",
                    "description_raw": "Lock Nut M10 SS 316",
                    "quantity": "100",
                    "unit_raw": "PCS",
                    "unit_price": "500.00",
                    "source_row": 1,
                    "source_sheet": "Sample PO Master",
                }
            ],
        },
    )
    _add_synthetic_inline_doc(
        db,
        org_id=org.id,
        batch_id=batch.id,
        filename="grn_1004_seed.json",
        doc_type="GRN",
        payload={
            "doc_type": "GRN",
            "doc_number_raw": "GRN-1004",
            "po_reference_raw": "PO-1004",
            "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
            "doc_date_iso": "2025-11-09",
            "currency": "INR",
            "lines": [
                {
                    "line_number": 1,
                    "grn_number": "GRN-1004",
                    "po_number": "PO-1004",
                    "sku_raw": "SS-NUT-M10-316",
                    "quantity": "100",
                    "unit_raw": "PCS",
                    "event_type": "ACCEPTED",
                    "event_date": "2025-11-09",
                    "source_row": 1,
                    "source_sheet": "Sample GRN Log",
                }
            ],
        },
    )
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="04_price_mismatch_inv.pdf", declared_doc_type="INVOICE", mime_type="application/pdf"
    )

    # 4. Tax & Grand Total arithmetic mismatch (PO-1013 + GRN-1013 + real PDF 13_tax_arithmetic_inv.pdf)
    _add_synthetic_inline_doc(
        db,
        org_id=org.id,
        batch_id=batch.id,
        filename="po_1013_seed.json",
        doc_type="PO",
        payload={
            "doc_type": "PO",
            "doc_number_raw": "PO-1013",
            "po_reference_raw": "PO-1013",
            "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
            "raw_gstin": "27AABCA1001F1Z2",
            "doc_date_iso": "2025-11-04",
            "currency": "INR",
            "lines": [
                {
                    "line_number": 1,
                    "po_number": "PO-1013",
                    "sku_raw": "SS-WASHER-10",
                    "description_raw": "Flat Washer 10mm",
                    "quantity": "100",
                    "unit_raw": "PCS",
                    "unit_price": "100.00",
                    "source_row": 1,
                    "source_sheet": "Sample PO Master",
                }
            ],
        },
    )
    _add_synthetic_inline_doc(
        db,
        org_id=org.id,
        batch_id=batch.id,
        filename="grn_1013_seed.json",
        doc_type="GRN",
        payload={
            "doc_type": "GRN",
            "doc_number_raw": "GRN-1013",
            "po_reference_raw": "PO-1013",
            "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
            "doc_date_iso": "2025-11-15",
            "currency": "INR",
            "lines": [
                {
                    "line_number": 1,
                    "grn_number": "GRN-1013",
                    "po_number": "PO-1013",
                    "sku_raw": "SS-WASHER-10",
                    "quantity": "100",
                    "unit_raw": "PCS",
                    "event_type": "ACCEPTED",
                    "event_date": "2025-11-15",
                    "source_row": 1,
                    "source_sheet": "Sample GRN Log",
                }
            ],
        },
    )
    _add_fixture_file(
        db, org_id=org.id, batch_id=batch.id, filename="13_tax_arithmetic_inv.pdf", declared_doc_type="INVOICE", mime_type="application/pdf"
    )

    # 5. Approved Alias example (PO-1010)
    sup_aarav = db.scalar(
        select(Supplier).where(
            Supplier.organization_id == org.id,
            Supplier.gstin == "27AABCA1001F1Z2",
        )
    )
    if sup_aarav:
        db.add(
            VendorAlias(
                organization_id=org.id,
                supplier_id=sup_aarav.id,
                alias_sku="VND-HEX-M10-SS",
                normalized_alias_sku="VND-HEX-M10-SS",
                canonical_sku="FAST-M10-304",
                alias_description="Supplier catalog code for Hex Bolt M10 SS 304",
                source_unit="PCS",
                target_unit="PCS",
                pack_conversion=Decimal("1.000000"),
                status="APPROVED",
            )
        )
        db.flush()

    run_reconciliation(
        db,
        org.id,
        actor_label="Sample Reconciliation Engine",
        commit=True,
    )
    return org, batch

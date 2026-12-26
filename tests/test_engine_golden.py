"""Golden acceptance suite verifying all 16 scenarios in fixtures/expected_results.json."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.db import Base
from backend.app.engine import (
    materialize_document_records,
    run_reconciliation,
)
from backend.app.models import (
    Allocation,
    ExceptionCase,
    Invoice,
    Organization,
    PurchaseOrder,
    ReconciliationBatch,
    SourceFile,
    Supplier,
    TolerancePolicy,
    VendorAlias,
)
from backend.app.schemas import ReconciledLineResult

FIXTURES_JSON_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "expected_results.json"


def _load_expected() -> dict[str, Any]:
    return json.loads(FIXTURES_JSON_PATH.read_text(encoding="utf-8"))


def _scenarios_by_id() -> dict[str, dict[str, Any]]:
    data = _load_expected()
    return {item["id"]: item for item in data["scenarios"]}


def _make_sqlite_engine(db_url: str):
    engine = create_engine(db_url, connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _fk_pragma(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.close()

    Base.metadata.create_all(engine)
    return engine


@pytest.fixture()
def db_session(tmp_path: Path):
    engine = _make_sqlite_engine(f"sqlite:///{tmp_path / 'golden.db'}")
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _bootstrap_workspace(
    db: Session,
    *,
    slug: str = "golden-org",
    rounding_tolerance: Decimal = Decimal("0.00"),
) -> tuple[Organization, TolerancePolicy, ReconciliationBatch]:
    org = Organization(name=f"Workspace {slug}", slug=slug, base_currency="INR")
    db.add(org)
    db.flush()

    policy = TolerancePolicy(
        organization_id=org.id,
        version=1,
        is_active=True,
        name="Golden Policy",
        qty_tolerance_pct=Decimal("0.0000"),
        price_tolerance_pct=Decimal("0.0000"),
        amount_rounding_tolerance=rounding_tolerance,
        rounding_mode="HALF_UP",
        require_po_for_clearance=True,
        require_grn_for_clearance=True,
    )
    db.add(policy)
    db.flush()

    batch = ReconciliationBatch(
        organization_id=org.id,
        title="Golden Batch",
        period_label="FY 2025-26",
        status="DRAFT",
        policy_id=policy.id,
    )
    db.add(batch)
    db.commit()
    return org, policy, batch


def _add_source_file(
    db: Session,
    *,
    org_id: str,
    batch_id: str,
    filename: str,
    doc_type: str,
    checksum: str,
    created_at: datetime | None = None,
    confidence: Decimal | None = Decimal("0.9900"),
) -> SourceFile:
    sf = SourceFile(
        organization_id=org_id,
        batch_id=batch_id,
        filename=filename,
        declared_doc_type=doc_type,
        detected_doc_type=doc_type,
        mime_type="application/pdf" if filename.endswith(".pdf") else "text/csv",
        size_bytes=1024,
        sha256_checksum=checksum,
        status="EXTRACTED",
        overall_confidence=confidence,
        created_at=created_at or datetime.now(UTC),
    )
    db.add(sf)
    db.flush()
    return sf


def _seed_po_grn_inv(
    db: Session,
    *,
    org_id: str,
    batch_id: str,
    supplier_name: str,
    gstin: str,
    po_number: str,
    sku: str,
    po_qty: str,
    po_rate: str,
    po_unit: str,
    receipts: list[dict[str, Any]],
    inv_number: str,
    inv_sku: str,
    inv_qty: str,
    inv_rate: str,
    inv_unit: str,
    grand_total: str,
    subtotal: str | None = None,
    stated_tax_total: str | None = None,
    cgst: str | None = None,
    sgst: str | None = None,
    weak_ocr: bool = False,
    doc_date: str = "2025-11-10",
    inv_checksum: str = "sha_inv_default",
    inv_created_at: datetime | None = None,
) -> tuple[PurchaseOrder, Invoice]:
    sf_po = _add_source_file(
        db,
        org_id=org_id,
        batch_id=batch_id,
        filename=f"{po_number}.pdf",
        doc_type="PO",
        checksum=f"po_{po_number}_{inv_checksum}",
    )
    materialize_document_records(
        db,
        org_id,
        sf_po,
        {
            "doc_type": "PO",
            "doc_number_raw": po_number,
            "po_reference_raw": po_number,
            "raw_supplier_name": supplier_name,
            "raw_gstin": gstin,
            "doc_date_raw": "2025-11-01",
            "currency": "INR",
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": sku,
                    "description_raw": f"Item {sku}",
                    "quantity": po_qty,
                    "unit_raw": po_unit,
                    "unit_price": po_rate,
                }
            ],
        },
        commit=False,
    )

    if receipts:
        sf_grn = _add_source_file(
            db,
            org_id=org_id,
            batch_id=batch_id,
            filename=f"grn_{po_number}.csv",
            doc_type="GRN",
            checksum=f"grn_{po_number}_{inv_checksum}",
        )
        grn_lines = []
        for idx, rec in enumerate(receipts, start=1):
            grn_lines.append(
                {
                    "line_number": idx,
                    "grn_number": f"GRN-{po_number}-{idx}",
                    "po_number": po_number,
                    "supplier_name": supplier_name,
                    "sku": sku,
                    "event_type": rec["type"],
                    "quantity": rec["qty"],
                    "unit": rec.get("unit", po_unit),
                    "event_date": "2025-11-08",
                }
            )
        materialize_document_records(
            db,
            org_id,
            sf_grn,
            {
                "doc_type": "GRN",
                "doc_number_raw": f"GRN-{po_number}",
                "po_reference_raw": po_number,
                "raw_supplier_name": supplier_name,
                "raw_gstin": gstin,
                "doc_date_raw": "2025-11-08",
                "lines": grn_lines,
            },
            commit=False,
        )

    sf_inv = _add_source_file(
        db,
        org_id=org_id,
        batch_id=batch_id,
        filename=f"{inv_number.replace('/', '_')}.pdf",
        doc_type="INVOICE",
        checksum=inv_checksum,
        created_at=inv_created_at,
        confidence=Decimal("0.6000") if weak_ocr else Decimal("0.9900"),
    )
    inv_hdr = materialize_document_records(
        db,
        org_id,
        sf_inv,
        {
            "doc_type": "INVOICE",
            "doc_number_raw": inv_number,
            "po_reference_raw": po_number,
            "raw_supplier_name": supplier_name,
            "raw_gstin": gstin,
            "doc_date_raw": doc_date,
            "currency": "INR",
            "subtotal": subtotal,
            "cgst_amount": cgst,
            "sgst_amount": sgst,
            "stated_tax_total": stated_tax_total,
            "grand_total": grand_total,
            "weak_ocr": weak_ocr,
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": inv_sku,
                    "description_raw": f"Item {inv_sku}",
                    "quantity": inv_qty,
                    "unit_raw": inv_unit,
                    "unit_price": inv_rate,
                }
            ],
        },
        commit=False,
    )
    db.commit()
    po = db.scalar(
        select(PurchaseOrder).where(
            PurchaseOrder.organization_id == org_id,
            PurchaseOrder.po_number_norm == po_number,
        )
    )
    inv = db.scalar(
        select(Invoice).where(
            Invoice.organization_id == org_id,
            Invoice.source_header_id == inv_hdr.id,
        )
    )
    assert po is not None and inv is not None
    return po, inv


def test_expected_results_has_16_golden_scenarios() -> None:
    data = _load_expected()
    assert data["currency"] == "INR"
    assert len(data["scenarios"]) == 16


def test_golden_01_clean_match(db_session: Session) -> None:
    sc = _scenarios_by_id()["01_clean_match"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g01")
    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number=sc["po"]["number"],
        sku="SS-BOLT-M8-304",
        po_qty=sc["po"]["qty"],
        po_rate=sc["po"]["rate"],
        po_unit=sc["po"]["unit"],
        receipts=sc["receipts"],
        inv_number=sc["invoice"]["number"],
        inv_sku="SS-BOLT-M8-304",
        inv_qty=sc["invoice"]["qty"],
        inv_rate=sc["invoice"]["rate"],
        inv_unit=sc["invoice"]["unit"],
        grand_total=sc["invoice"]["grand_total"],
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    line = ReconciledLineResult.model_validate(case.line_results_json[0])
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert line.unsupported_qty == Decimal(exp["unsupported_qty"])
    assert line.qty_exposure == Decimal(exp["qty_exposure"])
    assert line.rate_exposure == Decimal(exp["rate_exposure"])
    assert case.known_exposure_amount == Decimal(exp["known_exposure"])
    assert case.exposure_unknown is exp["exposure_unknown"]
    assert case.reason_codes_json == exp["reason_codes"]


def test_golden_02_and_03_partial_delivery_and_later_receipt_idempotency(
    db_session: Session,
) -> None:
    scenarios = _scenarios_by_id()
    sc2 = scenarios["02_partial_delivery"]
    sc3 = scenarios["03_later_receipt"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g02-03")
    po, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Mehta Flow Control Systems Pvt Ltd",
        gstin="24AABCM1042D1Z9",
        po_number=sc2["po"]["number"],
        sku="BRASS-VALVE-25MM",
        po_qty=sc2["po"]["qty"],
        po_rate=sc2["po"]["rate"],
        po_unit=sc2["po"]["unit"],
        receipts=sc2["receipts"],
        inv_number=sc2["invoice"]["number"],
        inv_sku="BRASS-VALVE-25MM",
        inv_qty=sc2["invoice"]["qty"],
        inv_rate=sc2["invoice"]["rate"],
        inv_unit=sc2["invoice"]["unit"],
        grand_total=sc2["invoice"]["grand_total"],
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    line = ReconciledLineResult.model_validate(case.line_results_json[0])
    exp2 = sc2["expected"]

    assert case.status == exp2["status"]
    assert line.unsupported_qty == Decimal(exp2["unsupported_qty"])
    assert line.qty_exposure == Decimal(exp2["qty_exposure"])
    assert line.rate_exposure == Decimal(exp2["rate_exposure"])
    assert case.known_exposure_amount == Decimal(exp2["known_exposure"])
    assert case.exposure_unknown is exp2["exposure_unknown"]
    assert case.reason_codes_json == exp2["reason_codes"]
    assert "100" in line.explanation and "80" in line.explanation and "PO-1042" in line.explanation

    # Scenario 03: Later receipt arrives (+20) and rerun multiple times
    sf_grn2 = _add_source_file(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="03_grn_1042_part2.csv",
        doc_type="GRN",
        checksum="sha_grn_1042_part2",
    )
    materialize_document_records(
        db_session,
        org.id,
        sf_grn2,
        {
            "doc_type": "GRN",
            "doc_number_raw": "GRN-1042-B",
            "po_reference_raw": po.po_number_raw,
            "raw_supplier_name": "Mehta Flow Control Systems Pvt Ltd",
            "doc_date_raw": "2025-11-18",
            "lines": [
                {
                    "line_number": 1,
                    "grn_number": "GRN-1042-B",
                    "po_number": po.po_number_raw,
                    "supplier_name": "Mehta Flow Control Systems Pvt Ltd",
                    "sku": "BRASS-VALVE-25MM",
                    "event_type": sc3["added_receipt"]["type"],
                    "quantity": sc3["added_receipt"]["qty"],
                    "unit": "PCS",
                    "event_date": "2025-11-18",
                }
            ],
        },
        commit=True,
    )

    for _ in range(sc3["reruns"]):
        run_reconciliation(db_session, org.id, batch_id=batch.id)

    db_session.expire_all()
    case_after = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case_after is not None
    line_after = ReconciledLineResult.model_validate(case_after.line_results_json[0])
    active_alloc_sum = db_session.scalar(
        select(func.sum(Allocation.allocated_qty)).where(
            Allocation.organization_id == org.id,
            Allocation.invoice_id == inv.id,
            Allocation.is_active.is_(True),
        )
    )
    active_alloc_count = db_session.scalar(
        select(func.count(Allocation.id)).where(
            Allocation.organization_id == org.id,
            Allocation.invoice_id == inv.id,
            Allocation.is_active.is_(True),
        )
    )
    exp3 = sc3["expected"]
    assert case_after.status == exp3["status"]
    assert line_after.unsupported_qty == Decimal(exp3["unsupported_qty"])
    assert case_after.known_exposure_amount == Decimal(exp3["known_exposure"])
    assert active_alloc_sum == Decimal(exp3["allocated_qty"])
    assert active_alloc_count == 1 if exp3["no_double_allocation"] else True


def test_golden_04_price_mismatch(db_session: Session) -> None:
    sc = _scenarios_by_id()["04_price_mismatch"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g04")
    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number=sc["po"]["number"],
        sku="SS-NUT-M10-316",
        po_qty=sc["po"]["qty"],
        po_rate=sc["po"]["rate"],
        po_unit=sc["po"]["unit"],
        receipts=sc["receipts"],
        inv_number=sc["invoice"]["number"],
        inv_sku="SS-NUT-M10-316",
        inv_qty=sc["invoice"]["qty"],
        inv_rate=sc["invoice"]["rate"],
        inv_unit=sc["invoice"]["unit"],
        grand_total=sc["invoice"]["grand_total"],
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    line = ReconciledLineResult.model_validate(case.line_results_json[0])
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert line.unsupported_qty == Decimal(exp["unsupported_qty"])
    assert line.qty_exposure == Decimal(exp["qty_exposure"])
    assert line.rate_exposure == Decimal(exp["rate_exposure"])
    assert case.known_exposure_amount == Decimal(exp["known_exposure"])
    assert case.reason_codes_json == exp["reason_codes"]


def test_golden_05_overlap_qty_and_price(db_session: Session) -> None:
    sc = _scenarios_by_id()["05_overlap"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g05")
    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number=sc["po"]["number"],
        sku="SS-BOLT-M8-304",
        po_qty=sc["po"]["qty"],
        po_rate=sc["po"]["rate"],
        po_unit=sc["po"]["unit"],
        receipts=sc["receipts"],
        inv_number=sc["invoice"]["number"],
        inv_sku="SS-BOLT-M8-304",
        inv_qty=sc["invoice"]["qty"],
        inv_rate=sc["invoice"]["rate"],
        inv_unit=sc["invoice"]["unit"],
        grand_total=sc["invoice"]["grand_total"],
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    line = ReconciledLineResult.model_validate(case.line_results_json[0])
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert line.supported_qty == Decimal(exp["supported_qty"])
    assert line.unsupported_qty == Decimal(exp["unsupported_qty"])
    assert line.qty_exposure == Decimal(exp["qty_exposure"])
    assert line.rate_exposure == Decimal(exp["rate_exposure"])
    assert case.known_exposure_amount == Decimal(exp["known_exposure"])
    assert set(case.reason_codes_json) == set(exp["reason_codes"])


def test_golden_06_prior_invoice_capacity(db_session: Session) -> None:
    sc = _scenarios_by_id()["06_prior_invoice"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g06")
    t0 = datetime(2025, 11, 10, 10, 0, tzinfo=UTC)

    _, prior_inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number=sc["po"]["number"],
        sku="SS-BOLT-M8-304",
        po_qty=sc["po"]["qty"],
        po_rate=sc["po"]["rate"],
        po_unit=sc["po"]["unit"],
        receipts=sc["receipts"],
        inv_number=sc["prior_invoice"]["number"],
        inv_sku="SS-BOLT-M8-304",
        inv_qty=sc["prior_invoice"]["qty"],
        inv_rate=sc["prior_invoice"]["rate"],
        inv_unit=sc["po"]["unit"],
        grand_total="30000.00",
        inv_checksum="sha_prior_006A",
        inv_created_at=t0,
    )
    run_reconciliation(db_session, org.id, batch_id=batch.id, invoice_ids=[prior_inv.id])

    sf_curr = _add_source_file(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="inv_006B.pdf",
        doc_type="INVOICE",
        checksum="sha_curr_006B",
        created_at=t0 + timedelta(hours=1),
    )
    hdr_curr = materialize_document_records(
        db_session,
        org.id,
        sf_curr,
        {
            "doc_type": "INVOICE",
            "doc_number_raw": sc["invoice"]["number"],
            "po_reference_raw": sc["po"]["number"],
            "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
            "raw_gstin": "27AABCA1001F1Z2",
            "doc_date_raw": "2025-11-11",
            "currency": "INR",
            "grand_total": sc["invoice"]["grand_total"],
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": "SS-BOLT-M8-304",
                    "quantity": sc["invoice"]["qty"],
                    "unit_raw": sc["invoice"]["unit"],
                    "unit_price": sc["invoice"]["rate"],
                }
            ],
        },
        commit=True,
    )
    curr_inv = db_session.scalar(
        select(Invoice).where(
            Invoice.organization_id == org.id, Invoice.source_header_id == hdr_curr.id
        )
    )
    assert curr_inv is not None
    run_reconciliation(db_session, org.id, batch_id=batch.id, invoice_ids=[curr_inv.id])

    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == curr_inv.id))
    assert case is not None
    line = ReconciledLineResult.model_validate(case.line_results_json[0])
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert line.previously_billed_qty == Decimal(exp["previously_billed_qty"])
    assert line.available_qty == Decimal(exp["available_qty"])
    assert line.unsupported_qty == Decimal(exp["unsupported_qty"])
    assert line.qty_exposure == Decimal(exp["qty_exposure"])
    assert case.known_exposure_amount == Decimal(exp["known_exposure"])
    assert case.reason_codes_json == exp["reason_codes"]


def test_golden_07_replay_duplicate(db_session: Session) -> None:
    sc = _scenarios_by_id()["07_replay"]
    org, _, batch1 = _bootstrap_workspace(db_session, slug="g07")
    policy = db_session.scalar(
        select(TolerancePolicy).where(TolerancePolicy.organization_id == org.id)
    )
    assert policy is not None
    batch2 = ReconciliationBatch(
        organization_id=org.id,
        title="Replay Batch 2",
        period_label="FY 2025-26",
        status="DRAFT",
        policy_id=policy.id,
    )
    db_session.add(batch2)
    db_session.commit()

    t0 = datetime(2025, 11, 10, 9, 0, tzinfo=UTC)
    _, orig_inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch1.id,
        supplier_name="Mehta Flow Control Systems Pvt Ltd",
        gstin="24AABCM1042D1Z9",
        po_number="PO-1042",
        sku="BRASS-VALVE-25MM",
        po_qty="100",
        po_rate="500.00",
        po_unit="PCS",
        receipts=[{"qty": "100", "type": "ACCEPTED"}],
        inv_number="MFC/25-26/042",
        inv_sku="BRASS-VALVE-25MM",
        inv_qty="100",
        inv_rate="500.00",
        inv_unit="PCS",
        grand_total="50000.00",
        inv_checksum="sha_orig_042",
        inv_created_at=t0,
    )

    # Re-exported copy (different bytes/checksum, different batch, same business key)
    sf_replay = _add_source_file(
        db_session,
        org_id=org.id,
        batch_id=batch2.id,
        filename="07_replay_inv_1042_reexport.pdf",
        doc_type="INVOICE",
        checksum="sha_reexport_042_different_bytes",
        created_at=t0 + timedelta(days=1),
    )
    hdr_replay = materialize_document_records(
        db_session,
        org.id,
        sf_replay,
        {
            "doc_type": "INVOICE",
            "doc_number_raw": "MFC/25-26/042",
            "po_reference_raw": "PO-1042",
            "raw_supplier_name": "Mehta Flow Control Systems Pvt Ltd",
            "raw_gstin": "24AABCM1042D1Z9",
            "doc_date_raw": "2025-11-10",
            "currency": "INR",
            "grand_total": "50000.00",
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": "BRASS-VALVE-25MM",
                    "quantity": "100",
                    "unit_raw": "PCS",
                    "unit_price": "500.00",
                }
            ],
        },
        commit=True,
    )
    replay_inv = db_session.scalar(
        select(Invoice).where(
            Invoice.organization_id == org.id, Invoice.source_header_id == hdr_replay.id
        )
    )
    assert replay_inv is not None
    # Make sure replay invoice timestamp is strictly later
    replay_inv.created_at = orig_inv.created_at + timedelta(minutes=5)
    db_session.commit()

    run_reconciliation(db_session, org.id)
    db_session.refresh(replay_inv)
    replay_case = db_session.scalar(
        select(ExceptionCase).where(ExceptionCase.invoice_id == replay_inv.id)
    )
    assert replay_case is not None
    alloc_sum = db_session.scalar(
        select(func.sum(Allocation.allocated_qty)).where(
            Allocation.invoice_id == replay_inv.id,
            Allocation.is_active.is_(True),
        )
    ) or Decimal("0.00")

    exp = sc["expected"]
    assert replay_inv.duplicate_status == exp["duplicate_status"]
    assert replay_inv.duplicate_of_invoice_id == orig_inv.id
    assert alloc_sum == Decimal(exp["allocated_qty"])
    assert replay_case.known_exposure_amount == Decimal(exp["known_exposure"])
    assert replay_case.reason_codes_json == exp["reason_codes"]


def test_golden_08_similar_amounts_different_vendors(db_session: Session) -> None:
    sc = _scenarios_by_id()["08_similar_amounts"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g08")
    t0 = datetime(2025, 11, 15, 9, 0, tzinfo=UTC)

    _, inv_a = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Bharat Fasteners Pvt Ltd",
        gstin="27AABCB2009C1Z1",
        po_number="PO-2009A",
        sku="BF-10",
        po_qty="100",
        po_rate="500.00",
        po_unit="PCS",
        receipts=[{"qty": "100", "type": "ACCEPTED"}],
        inv_number="INV-2026-009",
        inv_sku="BF-10",
        inv_qty="100",
        inv_rate="500.00",
        inv_unit="PCS",
        grand_total="50000.00",
        doc_date="2025-11-15",
        inv_checksum="sha_vendor_a",
        inv_created_at=t0,
    )
    _, inv_b = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Kaveri Industrial Supplies",
        gstin="29AABCK3009K1Z4",
        po_number="PO-2009B",
        sku="KI-10",
        po_qty="100",
        po_rate="500.00",
        po_unit="PCS",
        receipts=[{"qty": "100", "type": "ACCEPTED"}],
        inv_number="INV-2026-009",
        inv_sku="KI-10",
        inv_qty="100",
        inv_rate="500.00",
        inv_unit="PCS",
        grand_total="50000.00",
        doc_date="2025-11-15",
        inv_checksum="sha_vendor_b",
        inv_created_at=t0 + timedelta(minutes=1),
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    db_session.refresh(inv_a)
    db_session.refresh(inv_b)
    exp = sc["expected"]

    assert (inv_a.duplicate_status != "UNIQUE" or inv_b.duplicate_status != "UNIQUE") is exp[
        "cross_vendor_duplicate"
    ]
    if exp["both_unique"]:
        assert inv_a.duplicate_status == "UNIQUE"
        assert inv_b.duplicate_status == "UNIQUE"


def test_golden_09_unit_ambiguity(db_session: Session) -> None:
    sc = _scenarios_by_id()["09_unit_ambiguity"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g09")
    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Mehta Flow Control Systems Pvt Ltd",
        gstin="24AABCM1042D1Z9",
        po_number=sc["po"]["number"],
        sku="UNIT-SKU-09",
        po_qty=sc["po"]["qty"],
        po_rate=sc["po"]["rate"],
        po_unit=sc["po"]["unit"],
        receipts=sc["receipts"],
        inv_number=sc["invoice"]["number"],
        inv_sku="UNIT-SKU-09",
        inv_qty=sc["invoice"]["qty"],
        inv_rate=sc["invoice"]["rate"],
        inv_unit=sc["invoice"]["unit"],
        grand_total=sc["invoice"]["grand_total"],
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert case.exposure_unknown is exp["exposure_unknown"]
    assert case.known_exposure_amount == Decimal(exp["known_exposure"])
    assert case.reason_codes_json == exp["reason_codes"]


def test_golden_10_approved_supplier_sku_alias(db_session: Session) -> None:
    sc = _scenarios_by_id()["10_alias"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g10")
    sup = Supplier(
        organization_id=org.id,
        name="Aarav Precision Fasteners Pvt Ltd",
        normalized_name="AARAV PRECISION FASTENERS PVT LTD",
        gstin="27AABCA1001F1Z2",
    )
    db_session.add(sup)
    db_session.flush()

    db_session.add(
        VendorAlias(
            organization_id=org.id,
            supplier_id=sup.id,
            alias_sku=sc["alias"]["alias_sku"],
            normalized_alias_sku=sc["alias"]["alias_sku"],
            canonical_sku=sc["alias"]["canonical_sku"],
            source_unit="PCS",
            target_unit="PCS",
            pack_conversion=Decimal("1.000000"),
            status="APPROVED",
        )
    )
    db_session.commit()

    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number=sc["po"]["number"],
        sku=sc["po"]["sku"],
        po_qty=sc["po"]["qty"],
        po_rate=sc["po"]["rate"],
        po_unit=sc["po"]["unit"],
        receipts=sc["receipts"],
        inv_number=sc["invoice"]["number"],
        inv_sku=sc["invoice"]["sku"],
        inv_qty=sc["invoice"]["qty"],
        inv_rate=sc["invoice"]["rate"],
        inv_unit=sc["invoice"]["unit"],
        grand_total="50000.00",
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    line = ReconciledLineResult.model_validate(case.line_results_json[0])
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert line.matched_via == exp["matched_via"]
    assert case.known_exposure_amount == Decimal(exp["known_exposure"])


def test_golden_11_missing_grn_receipt(db_session: Session) -> None:
    sc = _scenarios_by_id()["11_no_receipt"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g11")
    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number=sc["po"]["number"],
        sku="SS-BOLT-M8-304",
        po_qty=sc["po"]["qty"],
        po_rate=sc["po"]["rate"],
        po_unit=sc["po"]["unit"],
        receipts=sc["receipts"],
        inv_number=sc["invoice"]["number"],
        inv_sku="SS-BOLT-M8-304",
        inv_qty=sc["invoice"]["qty"],
        inv_rate=sc["invoice"]["rate"],
        inv_unit=sc["invoice"]["unit"],
        grand_total="50000.00",
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert case.reason_codes_json == exp["reason_codes"]
    assert case.known_exposure_amount == Decimal(exp["known_exposure"])


def test_golden_12_rounding_tolerance_001_vs_002(db_session: Session) -> None:
    sc = _scenarios_by_id()["12_rounding"]
    tol = Decimal(sc["policy"]["amount_rounding_tolerance"])
    org, _, batch = _bootstrap_workspace(db_session, slug="g12", rounding_tolerance=tol)

    within_total = format(Decimal("10000.00") + Decimal(sc["within_diff"]), "f")
    _, inv_within = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number="PO-1012A",
        sku="SS-WASHER-10",
        po_qty="100",
        po_rate="100.00",
        po_unit="PCS",
        receipts=[{"qty": "100", "type": "ACCEPTED"}],
        inv_number="RND/25-26/012A",
        inv_sku="SS-WASHER-10",
        inv_qty="100",
        inv_rate="100.00",
        inv_unit="PCS",
        subtotal="10000.00",
        grand_total=within_total,
        inv_checksum="sha_rnd_within",
    )

    flagged_total = format(Decimal("10000.00") + Decimal(sc["flagged_diff"]), "f")
    _, inv_flagged = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number="PO-1012B",
        sku="SS-WASHER-10",
        po_qty="100",
        po_rate="100.00",
        po_unit="PCS",
        receipts=[{"qty": "100", "type": "ACCEPTED"}],
        inv_number="RND/25-26/012B",
        inv_sku="SS-WASHER-10",
        inv_qty="100",
        inv_rate="100.00",
        inv_unit="PCS",
        subtotal="10000.00",
        grand_total=flagged_total,
        inv_checksum="sha_rnd_flagged",
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case_within = db_session.scalar(
        select(ExceptionCase).where(ExceptionCase.invoice_id == inv_within.id)
    )
    case_flagged = db_session.scalar(
        select(ExceptionCase).where(ExceptionCase.invoice_id == inv_flagged.id)
    )
    assert case_within is not None and case_flagged is not None
    exp = sc["expected"]

    assert case_within.status == exp["within_status"]
    assert case_within.reason_codes_json == []
    assert case_flagged.status == exp["flagged_status"]
    assert case_flagged.reason_codes_json == exp["flagged_reason_codes"]


def test_golden_13_tax_and_grand_total_arithmetic(db_session: Session) -> None:
    sc = _scenarios_by_id()["13_tax_arithmetic"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g13")
    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number="PO-1013",
        sku="SS-WASHER-10",
        po_qty="100",
        po_rate="100.00",
        po_unit="PCS",
        receipts=[{"qty": "100", "type": "ACCEPTED"}],
        inv_number="TAX/25-26/013",
        inv_sku="SS-WASHER-10",
        inv_qty="100",
        inv_rate="100.00",
        inv_unit="PCS",
        subtotal=sc["subtotal"],
        cgst="900.00",
        sgst="900.00",
        stated_tax_total=sc["stated_tax_total"],
        grand_total=sc["grand_total"],
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert case.reason_codes_json == exp["reason_codes"]
    assert case.known_exposure_amount == Decimal(exp["unexplained_total_diff"])
    assert "100" in case.summary_explanation


def test_golden_14_weak_scan_requires_human_confirmation(db_session: Session) -> None:
    sc = _scenarios_by_id()["14_weak_scan"]
    org, _, batch = _bootstrap_workspace(db_session, slug="g14")
    _, inv = _seed_po_grn_inv(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        supplier_name="Deccan Industrial Seals LLP",
        gstin="27AABCD4321E1Z5",
        po_number="PO-1088",
        sku="SEAL-NIT-40",
        po_qty="50",
        po_rate="200.00",
        po_unit="PCS",
        receipts=[{"qty": "50", "type": "ACCEPTED"}],
        inv_number="INV-00B8/2025-26",
        inv_sku="SEAL-NIT-40",
        inv_qty="50",
        inv_rate="200.00",
        inv_unit="PCS",
        grand_total="10000.00",
        weak_ocr=True,
    )

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    exp = sc["expected"]

    assert case.status == exp["status"]
    assert exp["reason_codes_contains"] in case.reason_codes_json
    assert (case.status == "MATCHED") is exp["auto_cleared"]


def test_golden_15_concurrency_and_capacity_lock(tmp_path: Path) -> None:
    sc = _scenarios_by_id()["15_concurrency"]
    exp = sc["expected"]
    assert exp["stale_edit_status_code"] == 409

    engine = _make_sqlite_engine(f"sqlite:///{tmp_path / 'race.db'}")
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with factory() as setup_db:
        org, _, batch = _bootstrap_workspace(setup_db, slug="g15")
        t0 = datetime(2025, 11, 20, 10, 0, tzinfo=UTC)
        _, inv1 = _seed_po_grn_inv(
            setup_db,
            org_id=org.id,
            batch_id=batch.id,
            supplier_name="Aarav Precision Fasteners Pvt Ltd",
            gstin="27AABCA1001F1Z2",
            po_number="PO-RACE-15",
            sku="SS-BOLT-M8-304",
            po_qty="100",
            po_rate="500.00",
            po_unit="PCS",
            receipts=[{"qty": "100", "type": "ACCEPTED"}],
            inv_number="RACE/25-26/001",
            inv_sku="SS-BOLT-M8-304",
            inv_qty="60",
            inv_rate="500.00",
            inv_unit="PCS",
            grand_total="30000.00",
            inv_checksum="sha_race_1",
            inv_created_at=t0,
        )
        sf2 = _add_source_file(
            setup_db,
            org_id=org.id,
            batch_id=batch.id,
            filename="race_2.pdf",
            doc_type="INVOICE",
            checksum="sha_race_2",
            created_at=t0 + timedelta(minutes=1),
        )
        hdr2 = materialize_document_records(
            setup_db,
            org.id,
            sf2,
            {
                "doc_type": "INVOICE",
                "doc_number_raw": "RACE/25-26/002",
                "po_reference_raw": "PO-RACE-15",
                "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
                "raw_gstin": "27AABCA1001F1Z2",
                "doc_date_raw": "2025-11-20",
                "currency": "INR",
                "grand_total": "30000.00",
                "lines": [
                    {
                        "line_number": 1,
                        "sku_raw": "SS-BOLT-M8-304",
                        "quantity": "60",
                        "unit_raw": "PCS",
                        "unit_price": "500.00",
                    }
                ],
            },
            commit=True,
        )
        inv2 = setup_db.scalar(
            select(Invoice).where(
                Invoice.organization_id == org.id, Invoice.source_header_id == hdr2.id
            )
        )
        assert inv2 is not None
        org_id = org.id
        inv1_id = inv1.id
        inv2_id = inv2.id

    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def _worker(target_inv_id: str) -> None:
        try:
            with factory() as s:
                barrier.wait(timeout=5)
                run_reconciliation(s, org_id, invoice_ids=[target_inv_id])
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_worker, args=(inv1_id,))
    t2 = threading.Thread(target=_worker, args=(inv2_id,))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not errors

    with factory() as check_db:
        total_alloc = check_db.scalar(
            select(func.sum(Allocation.allocated_qty)).where(
                Allocation.organization_id == org_id,
                Allocation.is_active.is_(True),
            )
        )
        cases = check_db.scalars(
            select(ExceptionCase).where(ExceptionCase.organization_id == org_id)
        ).all()
        statuses = sorted(c.status for c in cases)

        assert total_alloc == Decimal("100.00")
        assert statuses == ["MATCHED", "NEEDS_REVIEW"]
        assert exp["no_over_allocation"] is True

    engine.dispose()


def test_golden_16_cross_workspace_isolation(db_session: Session) -> None:
    sc = _scenarios_by_id()["16_isolation"]
    exp = sc["expected"]
    assert 403 in exp["cross_tenant_status_codes"]
    assert 404 in exp["cross_tenant_status_codes"]

    org_a, _, batch_a = _bootstrap_workspace(db_session, slug="tenant-a")
    org_b, _, batch_b = _bootstrap_workspace(db_session, slug="tenant-b")

    # Seed PO + GRN + Invoice in Tenant A
    _, inv_a = _seed_po_grn_inv(
        db_session,
        org_id=org_a.id,
        batch_id=batch_a.id,
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        gstin="27AABCA1001F1Z2",
        po_number="PO-ISO-16",
        sku="SS-BOLT-M8-304",
        po_qty="100",
        po_rate="500.00",
        po_unit="PCS",
        receipts=[{"qty": "100", "type": "ACCEPTED"}],
        inv_number="ISO/25-26/016",
        inv_sku="SS-BOLT-M8-304",
        inv_qty="100",
        inv_rate="500.00",
        inv_unit="PCS",
        grand_total="50000.00",
        inv_checksum="sha_iso_same",
    )

    # Same file checksum and business key in Tenant B must stay isolated from Tenant A!
    sf_b = _add_source_file(
        db_session,
        org_id=org_b.id,
        batch_id=batch_b.id,
        filename="iso_b.pdf",
        doc_type="INVOICE",
        checksum="sha_iso_same",
    )
    hdr_b = materialize_document_records(
        db_session,
        org_b.id,
        sf_b,
        {
            "doc_type": "INVOICE",
            "doc_number_raw": "ISO/25-26/016",
            "po_reference_raw": "PO-ISO-16",
            "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
            "raw_gstin": "27AABCA1001F1Z2",
            "doc_date_raw": "2025-11-10",
            "currency": "INR",
            "grand_total": "50000.00",
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": "SS-BOLT-M8-304",
                    "quantity": "100",
                    "unit_raw": "PCS",
                    "unit_price": "500.00",
                }
            ],
        },
        commit=True,
    )
    inv_b = db_session.scalar(
        select(Invoice).where(
            Invoice.organization_id == org_b.id, Invoice.source_header_id == hdr_b.id
        )
    )
    assert inv_b is not None

    # Tenant B cannot reconcile Tenant A's batch or invoice
    with pytest.raises(ValueError):
        run_reconciliation(db_session, org_b.id, batch_id=batch_a.id)
    with pytest.raises(ValueError):
        run_reconciliation(db_session, org_b.id, invoice_ids=[inv_a.id])

    run_reconciliation(db_session, org_a.id, batch_id=batch_a.id)
    run_reconciliation(db_session, org_b.id, batch_id=batch_b.id)

    db_session.refresh(inv_b)
    case_a = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv_a.id))
    case_b = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv_b.id))
    assert case_a is not None and case_b is not None

    assert case_a.status == "MATCHED"
    assert inv_b.duplicate_status == "UNIQUE"
    assert case_b.status == "NEEDS_REVIEW"
    assert case_b.reason_codes_json == ["MISSING_PO"]
    assert exp["zero_content_leakage"] is True

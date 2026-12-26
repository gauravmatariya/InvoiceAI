"""Edge-case unit and integration tests for InvoiceAI matching engine."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.db import Base
from backend.app.engine import (
    AliasInput,
    DuplicateCheckCandidate,
    InvoiceInput,
    InvoiceLineInput,
    POInput,
    PolicyInput,
    POLineInput,
    ReceiptInput,
    SourceFileCandidate,
    are_attributes_compatible,
    compute_indian_fy,
    detect_duplicates_for_workspace,
    detect_invoice_duplicate,
    extract_sku_attributes,
    match_invoice,
    materialize_document_records,
    normalize_doc_number,
    normalize_unit,
    normalize_whitespace_upper,
    parse_date_explicit,
    parse_indian_decimal,
    run_reconciliation,
    validate_gstin,
)
from backend.app.models import (
    AuditEvent,
    Decision,
    ExceptionCase,
    Invoice,
    Organization,
    PurchaseOrder,
    ReconciliationBatch,
    SourceFile,
    TolerancePolicy,
)


@pytest.fixture()
def db_session(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'edge.db'}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _fk_pragma(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _setup_org(
    db: Session, slug: str = "edge-org"
) -> tuple[Organization, TolerancePolicy, ReconciliationBatch]:
    org = Organization(name="Edge Org", slug=slug, base_currency="INR")
    db.add(org)
    db.flush()
    pol = TolerancePolicy(organization_id=org.id, version=1, is_active=True)
    db.add(pol)
    db.flush()
    batch = ReconciliationBatch(
        organization_id=org.id,
        title="Edge Batch",
        period_label="FY 2025-26",
        status="DRAFT",
        policy_id=pol.id,
    )
    db.add(batch)
    db.commit()
    return org, pol, batch


def _add_sf(
    db: Session, *, org_id: str, batch_id: str, filename: str, doc_type: str, checksum: str
) -> SourceFile:
    sf = SourceFile(
        organization_id=org_id,
        batch_id=batch_id,
        filename=filename,
        declared_doc_type=doc_type,
        detected_doc_type=doc_type,
        mime_type="application/pdf",
        size_bytes=512,
        sha256_checksum=checksum,
        status="EXTRACTED",
    )
    db.add(sf)
    db.flush()
    return sf


# ---------------------------------------------------------------------------
# Normalizer tests
# ---------------------------------------------------------------------------


def test_normalizer_doc_numbers_and_leading_zeros() -> None:
    assert (
        normalize_whitespace_upper("  aarav   precision \t fasteners ")
        == "AARAV PRECISION FASTENERS"
    )
    assert normalize_doc_number("0042") == "0042"
    assert normalize_doc_number("00091") == "00091"
    assert normalize_doc_number(" PO-1042 ") == "PO-1042"
    assert normalize_doc_number(" apf / 25-26 / 001 ") == "APF/25-26/001"
    assert normalize_doc_number("0042") != normalize_doc_number("42")


def test_parse_indian_decimal_valid_and_invalid() -> None:
    assert parse_indian_decimal("1,25,000.50") == (Decimal("125000.50"), None)
    assert parse_indian_decimal("₹ 10,000.00") == (Decimal("10000.00"), None)
    assert parse_indian_decimal("INR 10,00,000") == (Decimal("1000000"), None)
    assert parse_indian_decimal("500") == (Decimal("500"), None)
    assert parse_indian_decimal("0.00") == (Decimal("0.00"), None)
    assert parse_indian_decimal("(1,250.25)") == (Decimal("-1250.25"), None)
    assert parse_indian_decimal("-₹ 2,500.00") == (Decimal("-2500.00"), None)

    for bad in (
        "",
        "  ",
        None,
        "-",
        "N/A",
        "118?0.00",
        "12,50",
        "1.250,50",
        "1,23,45",
        True,
        float("nan"),
    ):
        val, reason = parse_indian_decimal(bad)
        assert val is None, f"Expected None for {bad!r}, got {val!r}"
        assert reason is not None


def test_parse_date_explicit_and_indian_fy() -> None:
    assert parse_date_explicit("2025-11-14") == (date(2025, 11, 14), False, None)
    assert parse_date_explicit("14-Nov-2025") == (date(2025, 11, 14), False, None)
    assert parse_date_explicit("25/11/2025") == (date(2025, 11, 25), False, None)
    assert parse_date_explicit("05/05/2025") == (date(2025, 5, 5), False, None)

    ambig = parse_date_explicit("04/05/2025")
    assert ambig.parsed_date is None
    assert ambig.date_ambiguous is True

    ambig_2yr = parse_date_explicit("14-11-25")
    assert ambig_2yr.parsed_date is None
    assert ambig_2yr.date_ambiguous is True

    assert compute_indian_fy(date(2025, 4, 1)) == "2025-26"
    assert compute_indian_fy(date(2026, 3, 31)) == "2025-26"
    assert compute_indian_fy(date(2025, 3, 31)) == "2024-25"
    assert compute_indian_fy(None, fallback_text="APF/25-26/001") == "2025-26"


def test_units_gstin_and_sku_attributes() -> None:
    assert normalize_unit("pieces") == "PCS"
    assert normalize_unit("NOS.") == "PCS"
    assert normalize_unit("Cartons") == "CTN"
    assert normalize_unit("boxes") == "BOX"
    assert normalize_unit("Kgs") == "KG"
    assert normalize_unit("meters") == "MTR"
    assert normalize_unit("Sets") == "SET"
    assert normalize_unit("litres") == "LTR"

    assert validate_gstin("27AABCA1001F1Z2") is True
    assert validate_gstin("24aabcm1042d1z9") is True
    assert validate_gstin("99AABCD1234E1Z5") is True
    assert validate_gstin("45AABCA1001F1Z2") is False
    assert validate_gstin("27AABCA1001F") is False

    a1 = extract_sku_attributes("Hex Bolt M8x30 SS 304 8mm")
    a2 = extract_sku_attributes("Hex Bolt M10x30 SS 316 10mm")
    assert "M8" in a1["dimensions"] and "8MM" in a1["dimensions"] and "304" in a1["grades"]
    assert "M10" in a2["dimensions"] and "10MM" in a2["dimensions"] and "316" in a2["grades"]
    compat, conflicts = are_attributes_compatible(a1, a2)
    assert compat is False
    assert len(conflicts) >= 3


# ---------------------------------------------------------------------------
# Deduplicator tests
# ---------------------------------------------------------------------------


def test_deduplicator_file_business_possible_and_cross_vendor() -> None:
    t0 = datetime(2025, 11, 10, 9, 0, tzinfo=UTC)
    f1 = SourceFileCandidate("sf1", "org1", "abc123", "EXTRACTED", t0, "inv1")
    f_rej = SourceFileCandidate("sf_rej", "org1", "rej999", "REJECTED", t0, None)
    f2 = SourceFileCandidate("sf2", "org1", "abc123", "EXTRACTED", t0 + timedelta(hours=1), "inv2")
    f3 = SourceFileCandidate("sf3", "org1", "rej999", "EXTRACTED", t0 + timedelta(hours=1), "inv3")

    c1 = DuplicateCheckCandidate(
        invoice_id="inv1",
        organization_id="org1",
        source_file_id="sf1",
        sha256_checksum="abc123",
        supplier_id="supA",
        doc_type="INVOICE",
        doc_number_norm="INV/25-26/001",
        financial_year="2025-26",
        doc_date=date(2025, 11, 10),
        grand_total=Decimal("50000.00"),
        created_at=t0,
    )
    c2_file_dup = DuplicateCheckCandidate(
        invoice_id="inv2",
        organization_id="org1",
        source_file_id="sf2",
        sha256_checksum="abc123",
        supplier_id="supA",
        doc_type="INVOICE",
        doc_number_norm="OTHER-NUM",
        financial_year="2025-26",
        doc_date=date(2025, 11, 12),
        grand_total=Decimal("1000.00"),
        created_at=t0 + timedelta(hours=1),
    )
    c3_rejected_hash = DuplicateCheckCandidate(
        invoice_id="inv3",
        organization_id="org1",
        source_file_id="sf3",
        sha256_checksum="rej999",
        supplier_id="supA",
        doc_type="INVOICE",
        doc_number_norm="INV/25-26/003",
        financial_year="2025-26",
        doc_date=date(2025, 11, 25),
        grand_total=Decimal("7777.00"),
        created_at=t0 + timedelta(hours=1),
    )
    c4_amt_close_date = DuplicateCheckCandidate(
        invoice_id="inv4",
        organization_id="org1",
        source_file_id="sf4",
        sha256_checksum="diff4",
        supplier_id="supA",
        doc_type="INVOICE",
        doc_number_norm="INV/25-26/099",
        financial_year="2025-26",
        doc_date=date(2025, 11, 16),  # within 7 days of Nov 10
        grand_total=Decimal("50000.00"),
        created_at=t0 + timedelta(hours=2),
    )
    c5_similar_num = DuplicateCheckCandidate(
        invoice_id="inv5",
        organization_id="org1",
        source_file_id="sf5",
        sha256_checksum="diff5",
        supplier_id="supA",
        doc_type="INVOICE",
        doc_number_norm="INV-25-26-001",  # skeleton match with INV/25-26/001
        financial_year="2025-26",
        doc_date=date(2025, 12, 1),
        grand_total=Decimal("42000.00"),
        created_at=t0 + timedelta(hours=3),
    )
    c6_seq_next = DuplicateCheckCandidate(
        invoice_id="inv6",
        organization_id="org1",
        source_file_id="sf6",
        sha256_checksum="diff6",
        supplier_id="supA",
        doc_type="INVOICE",
        doc_number_norm="INV/25-26/002",  # sequential next invoice!
        financial_year="2025-26",
        doc_date=date(2025, 12, 5),
        grand_total=Decimal("31000.00"),
        created_at=t0 + timedelta(hours=4),
    )
    c7_other_vendor = DuplicateCheckCandidate(
        invoice_id="inv7",
        organization_id="org1",
        source_file_id="sf7",
        sha256_checksum="diff7",
        supplier_id="supB",
        doc_type="INVOICE",
        doc_number_norm="INV/25-26/001",
        financial_year="2025-26",
        doc_date=date(2025, 11, 10),
        grand_total=Decimal("50000.00"),
        created_at=t0 + timedelta(hours=5),
    )

    res = detect_duplicates_for_workspace(
        [
            c1,
            c2_file_dup,
            c3_rejected_hash,
            c4_amt_close_date,
            c5_similar_num,
            c6_seq_next,
            c7_other_vendor,
        ],
        workspace_files=[f1, f_rej, f2, f3],
    )
    assert res["inv1"].duplicate_status == "UNIQUE"
    assert res["inv2"].duplicate_status == "CONFIRMED_FILE_DUPLICATE"
    assert res["inv2"].duplicate_of_invoice_id == "inv1"
    assert res["inv3"].duplicate_status == "UNIQUE"
    assert res["inv4"].duplicate_status == "POSSIBLE_DUPLICATE"
    assert res["inv5"].duplicate_status == "POSSIBLE_DUPLICATE"
    assert res["inv6"].duplicate_status == "UNIQUE"
    assert res["inv7"].duplicate_status == "UNIQUE"

    # Cross-org never matches
    c_other_org = DuplicateCheckCandidate(
        invoice_id="inv_other_org",
        organization_id="org2",
        supplier_id="supA",
        doc_type="INVOICE",
        doc_number_norm="INV/25-26/001",
        financial_year="2025-26",
        sha256_checksum="abc123",
    )
    assert detect_invoice_duplicate(c_other_org, [c1], [f1]).duplicate_status == "UNIQUE"


# ---------------------------------------------------------------------------
# Pure matcher edge cases
# ---------------------------------------------------------------------------


def test_split_po_lines_and_po_level_grn_no_double_counting() -> None:
    po = POInput(
        purchase_order_id="po1",
        po_number_raw="PO-SPLIT-1",
        po_number_norm="PO-SPLIT-1",
        supplier_id="sup1",
        supplier_name="Vendor One",
        lines=[
            POLineInput("pl1", "po1", 1, "SS-BOLT-M8", Decimal("60"), Decimal("500.00"), "PCS"),
            POLineInput("pl2", "po1", 2, "SS-BOLT-M8", Decimal("40"), Decimal("500.00"), "PCS"),
        ],
    )
    # Single PO-level GRN of 90 PCS must distribute 60 + 30 (NOT 90 + 90!)
    receipts = [
        ReceiptInput(
            "r1", "po1", None, "sup1", "GRN-1", "SS-BOLT-M8", "ACCEPTED", Decimal("90"), "PCS"
        )
    ]
    inv = InvoiceInput(
        invoice_id="inv1",
        organization_id="org1",
        supplier_id="sup1",
        supplier_name="Vendor One",
        invoice_number_raw="INV-SPLIT-1",
        po_reference_raw="PO-SPLIT-1",
        grand_total=Decimal("50000.00"),
        lines=[
            InvoiceLineInput(
                "il1",
                1,
                "SS-BOLT-M8",
                "SS-BOLT-M8",
                "Bolt",
                Decimal("100"),
                "PCS",
                "PCS",
                Decimal("500.00"),
            )
        ],
    )

    out = match_invoice(invoice=inv, candidate_pos=[po], receipts=receipts)
    assert out.status == "NEEDS_REVIEW"
    assert out.reason_codes == ["PARTIAL_DELIVERY"]
    assert out.line_results[0].ordered_qty == Decimal("100")
    assert out.line_results[0].accepted_qty == Decimal("90")
    assert out.line_results[0].supported_qty == Decimal("90")
    assert out.line_results[0].unsupported_qty == Decimal("10")
    assert out.known_exposure_amount == Decimal("5000.00")
    assert len(out.allocations_to_create) == 2
    assert sum(q for _, _, q, _ in out.allocations_to_create) == Decimal("90")


def test_returns_and_rejected_receipts() -> None:
    po = POInput(
        purchase_order_id="po1",
        po_number_raw="PO-RET",
        po_number_norm="PO-RET",
        supplier_id="sup1",
        lines=[
            POLineInput("pl1", "po1", 1, "VALVE-25MM", Decimal("100"), Decimal("200.00"), "PCS")
        ],
    )
    receipts = [
        ReceiptInput(
            "r1", "po1", "pl1", "sup1", "G1", "VALVE-25MM", "ACCEPTED", Decimal("100"), "PCS"
        ),
        ReceiptInput(
            "r2", "po1", "pl1", "sup1", "G2", "VALVE-25MM", "RETURNED", Decimal("25"), "PCS"
        ),
        ReceiptInput(
            "r3", "po1", "pl1", "sup1", "G3", "VALVE-25MM", "REJECTED", Decimal("15"), "PCS"
        ),
    ]
    inv = InvoiceInput(
        invoice_id="inv1",
        organization_id="org1",
        supplier_id="sup1",
        invoice_number_raw="INV-RET",
        po_reference_raw="PO-RET",
        grand_total=Decimal("20000.00"),
        lines=[
            InvoiceLineInput(
                "il1",
                1,
                "VALVE-25MM",
                "VALVE-25MM",
                "Valve",
                Decimal("100"),
                "PCS",
                "PCS",
                Decimal("200.00"),
            )
        ],
    )
    out = match_invoice(invoice=inv, candidate_pos=[po], receipts=receipts)
    assert out.status == "NEEDS_REVIEW"
    assert out.reason_codes == ["PARTIAL_DELIVERY"]
    assert out.line_results[0].accepted_qty == Decimal("75")
    assert out.line_results[0].unsupported_qty == Decimal("25")
    assert out.known_exposure_amount == Decimal("5000.00")


def test_missing_po_ambiguous_po_cross_vendor_and_mixed_currencies() -> None:
    po_a = POInput(
        purchase_order_id="po_a",
        po_number_raw="PO-100",
        po_number_norm="PO-100",
        supplier_id="supA",
        supplier_name="Alpha Corp",
        currency="INR",
        lines=[POLineInput("pl_a", "po_a", 1, "SKU1", Decimal("10"), Decimal("100.00"), "PCS")],
    )
    po_a_dup = POInput(
        purchase_order_id="po_a2",
        po_number_raw="PO-100",
        po_number_norm="PO-100",
        supplier_id="supA",
        supplier_name="Alpha Corp",
        currency="INR",
        lines=[POLineInput("pl_a2", "po_a2", 1, "SKU1", Decimal("10"), Decimal("100.00"), "PCS")],
    )

    # 1. Missing PO
    inv_missing = InvoiceInput(
        invoice_id="i_miss",
        organization_id="org1",
        supplier_id="supA",
        po_reference_raw=None,
        grand_total=Decimal("1000.00"),
        lines=[
            InvoiceLineInput(
                "il", 1, "SKU1", "SKU1", "Item", Decimal("10"), "PCS", "PCS", Decimal("100.00")
            )
        ],
    )
    res_miss = match_invoice(invoice=inv_missing, candidate_pos=[po_a], receipts=[])
    assert res_miss.status == "NEEDS_REVIEW"
    assert "MISSING_PO" in res_miss.reason_codes
    assert res_miss.exposure_unknown is True

    # 2. Ambiguous PO
    inv_ambig = InvoiceInput(
        invoice_id="i_amb",
        organization_id="org1",
        supplier_id="supA",
        supplier_name="Alpha Corp",
        po_reference_raw="PO-100",
        grand_total=Decimal("1000.00"),
        lines=[
            InvoiceLineInput(
                "il", 1, "SKU1", "SKU1", "Item", Decimal("10"), "PCS", "PCS", Decimal("100.00")
            )
        ],
    )
    res_ambig = match_invoice(invoice=inv_ambig, candidate_pos=[po_a, po_a_dup], receipts=[])
    assert res_ambig.status == "NEEDS_REVIEW"
    assert "AMBIGUOUS_PO" in res_ambig.reason_codes
    assert res_ambig.exposure_unknown is True

    # 3. Cross-vendor rejection
    inv_cross = InvoiceInput(
        invoice_id="i_cross",
        organization_id="org1",
        supplier_id="supB",
        supplier_name="Beta Industries",
        po_reference_raw="PO-100",
        grand_total=Decimal("1000.00"),
        lines=[
            InvoiceLineInput(
                "il", 1, "SKU1", "SKU1", "Item", Decimal("10"), "PCS", "PCS", Decimal("100.00")
            )
        ],
    )
    res_cross = match_invoice(invoice=inv_cross, candidate_pos=[po_a], receipts=[])
    assert res_cross.status == "NEEDS_REVIEW"
    assert "SUPPLIER_MISMATCH" in res_cross.reason_codes
    assert res_cross.matched_po_id is None
    assert res_cross.exposure_unknown is True

    # 4. Mixed currencies (USD invoice vs INR PO)
    inv_usd = InvoiceInput(
        invoice_id="i_usd",
        organization_id="org1",
        supplier_id="supA",
        supplier_name="Alpha Corp",
        po_reference_raw="PO-100",
        currency="USD",
        grand_total=Decimal("1000.00"),
        lines=[
            InvoiceLineInput(
                "il", 1, "SKU1", "SKU1", "Item", Decimal("10"), "PCS", "PCS", Decimal("100.00")
            )
        ],
    )
    res_usd = match_invoice(invoice=inv_usd, candidate_pos=[po_a], receipts=[])
    assert res_usd.status == "NEEDS_REVIEW"
    assert "CURRENCY_MISMATCH" in res_usd.reason_codes
    assert res_usd.exposure_unknown is True
    assert res_usd.known_exposure_amount == Decimal("0.00")


def test_credit_note_cancelled_ambiguous_date_missing_amount_and_pack_conversion() -> None:
    po = POInput(
        purchase_order_id="po1",
        po_number_raw="PO-PACK",
        po_number_norm="PO-PACK",
        supplier_id="sup1",
        lines=[
            POLineInput(
                "pl1",
                "po1",
                1,
                "BOLT-M8-304",
                Decimal("100"),
                Decimal("500.00"),
                "PCS",
                "Hex Bolt M8 SS 304",
            )
        ],
    )
    receipts = [
        ReceiptInput(
            "r1", "po1", "pl1", "sup1", "G1", "BOLT-M8-304", "ACCEPTED", Decimal("100"), "PCS"
        )
    ]

    # Credit Note -> manual review, zero positive allocations
    cn = InvoiceInput(
        invoice_id="cn1",
        organization_id="org1",
        doc_type="CREDIT_NOTE",
        supplier_id="sup1",
        po_reference_raw="PO-PACK",
        grand_total=Decimal("-5000.00"),
    )
    res_cn = match_invoice(invoice=cn, candidate_pos=[po], receipts=receipts)
    assert res_cn.status == "NEEDS_REVIEW"
    assert "UNSUPPORTED_DOC_TYPE" in res_cn.reason_codes
    assert res_cn.exposure_unknown is True
    assert res_cn.allocations_to_create == []

    # Cancelled invoice -> manual review, zero allocations
    cancelled = InvoiceInput(
        invoice_id="can1",
        organization_id="org1",
        doc_type="INVOICE",
        is_cancelled=True,
        supplier_id="sup1",
        po_reference_raw="PO-PACK",
        grand_total=Decimal("50000.00"),
    )
    res_can = match_invoice(invoice=cancelled, candidate_pos=[po], receipts=receipts)
    assert res_can.status == "NEEDS_REVIEW"
    assert res_can.reason_codes == ["CANCELLED_DOCUMENT"]
    assert res_can.allocations_to_create == []

    # Ambiguous date + missing line rate (never silently replaced with 0)
    ambig_inv = InvoiceInput(
        invoice_id="amb1",
        organization_id="org1",
        supplier_id="sup1",
        po_reference_raw="PO-PACK",
        doc_date_raw="04/05/2025",
        date_ambiguous=True,
        grand_total=None,
        lines=[
            InvoiceLineInput(
                "il1", 1, "BOLT-M8-304", "BOLT-M8-304", "Bolt", Decimal("100"), "PCS", "PCS", None
            )
        ],
    )
    res_amb = match_invoice(invoice=ambig_inv, candidate_pos=[po], receipts=receipts)
    assert res_amb.status == "NEEDS_REVIEW"
    assert "DATE_AMBIGUOUS" in res_amb.reason_codes
    assert "MISSING_REQUIRED_AMOUNT" in res_amb.reason_codes
    assert "MISSING_LINE_AMOUNT" in res_amb.reason_codes
    assert res_amb.billed_amount is None
    assert res_amb.exposure_unknown is True

    # Approved alias WITH pack_conversion (10 CTN -> 100 PCS)
    alias_pack = AliasInput(
        alias_id="al1",
        supplier_id="sup1",
        alias_sku_norm="VND-CARTON-M8",
        canonical_sku_norm="BOLT-M8-304",
        source_unit="CTN",
        target_unit="PCS",
        pack_conversion=Decimal("10"),
        status="APPROVED",
    )
    inv_pack = InvoiceInput(
        invoice_id="pk1",
        organization_id="org1",
        supplier_id="sup1",
        po_reference_raw="PO-PACK",
        grand_total=Decimal("50000.00"),
        lines=[
            InvoiceLineInput(
                "il1",
                1,
                "VND-CARTON-M8",
                "VND-CARTON-M8",
                "Carton",
                Decimal("10"),
                "CTN",
                "CTN",
                Decimal("5000.00"),
            )
        ],
    )
    res_pack = match_invoice(
        invoice=inv_pack, candidate_pos=[po], receipts=receipts, aliases=[alias_pack]
    )
    assert res_pack.status == "MATCHED"
    assert res_pack.line_results[0].matched_via == "approved_alias"
    assert res_pack.line_results[0].supported_qty == Decimal("100")
    assert res_pack.known_exposure_amount == Decimal("0.00")

    # Unmatched SKU gets candidate suggestions but NEVER auto-clears
    inv_fuzzy = InvoiceInput(
        invoice_id="fz1",
        organization_id="org1",
        supplier_id="sup1",
        po_reference_raw="PO-PACK",
        grand_total=Decimal("50000.00"),
        lines=[
            InvoiceLineInput(
                "il1",
                1,
                "BOLT-M8-304-NEW",
                "BOLT-M8-304-NEW",
                "Hex Bolt M8 SS 304",
                Decimal("100"),
                "PCS",
                "PCS",
                Decimal("500.00"),
            )
        ],
    )
    res_fuzzy = match_invoice(invoice=inv_fuzzy, candidate_pos=[po], receipts=receipts)
    assert res_fuzzy.status == "NEEDS_REVIEW"
    assert "UNMATCHED_SKU" in res_fuzzy.reason_codes
    assert len(res_fuzzy.line_results[0].sku_candidates) == 1
    assert res_fuzzy.line_results[0].sku_candidates[0]["sku_norm"] == "BOLT-M8-304"

    # Favourable rate difference + tax component mismatch
    inv_fav = InvoiceInput(
        invoice_id="fv1",
        organization_id="org1",
        supplier_id="sup1",
        po_reference_raw="PO-PACK",
        subtotal=Decimal("45000.00"),
        cgst_amount=Decimal("4000.00"),
        sgst_amount=Decimal("4000.00"),
        stated_tax_total=Decimal("8100.00"),  # mismatch 100 vs 8000
        grand_total=Decimal("53100.00"),
        lines=[
            InvoiceLineInput(
                "il1",
                1,
                "BOLT-M8-304",
                "BOLT-M8-304",
                "Bolt",
                Decimal("100"),
                "PCS",
                "PCS",
                Decimal("450.00"),
            )
        ],
    )
    res_fav = match_invoice(
        invoice=inv_fav,
        candidate_pos=[po],
        receipts=receipts,
        policy=PolicyInput(amount_rounding_tolerance=Decimal("0.01")),
    )
    assert res_fav.favourable_variance_amount == Decimal("5000.00")
    assert "TAX_MISMATCH" in res_fav.reason_codes


# ---------------------------------------------------------------------------
# DB service edge cases: leading-zero PO/GRN, conflicting suppliers, STALE
# ---------------------------------------------------------------------------


def test_db_leading_zero_preservation_and_resolved_override_stale_lifecycle(
    db_session: Session,
) -> None:
    org, _, batch = _setup_org(db_session, slug="edge-db-1")

    sf_po = _add_sf(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="po_0042.xlsx",
        doc_type="PO",
        checksum="po0042",
    )
    materialize_document_records(
        db_session,
        org.id,
        sf_po,
        {
            "doc_type": "PO",
            "doc_number_raw": "0042",
            "raw_supplier_name": "Mehta Flow Control Systems Pvt Ltd",
            "raw_gstin": "24AABCM1042D1Z9",
            "lines": [
                {
                    "line_number": 1,
                    "po_number": "0042",
                    "sku_raw": "BRASS-VALVE-25MM",
                    "quantity": "50",
                    "unit_raw": "PCS",
                    "unit_price": "500.00",
                }
            ],
        },
        commit=True,
    )
    po = db_session.scalar(select(PurchaseOrder).where(PurchaseOrder.organization_id == org.id))
    assert po is not None
    assert po.po_number_norm == "0042"

    # Partial GRN 00091 (40 accepted)
    sf_grn = _add_sf(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="grn_00091.csv",
        doc_type="GRN",
        checksum="grn00091",
    )
    materialize_document_records(
        db_session,
        org.id,
        sf_grn,
        {
            "doc_type": "GRN",
            "doc_number_raw": "00091",
            "po_reference_raw": "0042",
            "raw_supplier_name": "Mehta Flow Control Systems Pvt Ltd",
            "lines": [
                {
                    "line_number": 1,
                    "grn_number": "00091",
                    "po_number": "0042",
                    "sku_raw": "BRASS-VALVE-25MM",
                    "event_type": "ACCEPTED",
                    "quantity": "40",
                    "unit_raw": "PCS",
                }
            ],
        },
        commit=True,
    )

    sf_inv = _add_sf(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="inv_0042.pdf",
        doc_type="INVOICE",
        checksum="inv0042",
    )
    hdr_inv = materialize_document_records(
        db_session,
        org.id,
        sf_inv,
        {
            "doc_type": "INVOICE",
            "doc_number_raw": "MFC/25-26/0042",
            "po_reference_raw": "0042",
            "raw_supplier_name": "Mehta Flow Control Systems Pvt Ltd",
            "raw_gstin": "24AABCM1042D1Z9",
            "doc_date_raw": "2025-11-20",
            "grand_total": "25000.00",
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": "BRASS-VALVE-25MM",
                    "quantity": "50",
                    "unit_raw": "PCS",
                    "unit_price": "500.00",
                }
            ],
        },
        commit=True,
    )
    inv = db_session.scalar(select(Invoice).where(Invoice.source_header_id == hdr_inv.id))
    assert inv is not None

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    assert case.status == "NEEDS_REVIEW"
    assert case.known_exposure_amount == Decimal("5000.00")

    # Simulate human override resolution
    case.status = "RESOLVED_OVERRIDE"
    case.resolution_reason = "Approved short shipment advance"
    db_session.commit()

    # Now a new GRN arrives -> MUST mark RESOLVED_OVERRIDE ExceptionCase as STALE!
    sf_grn2 = _add_sf(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="grn_00092.csv",
        doc_type="GRN",
        checksum="grn00092",
    )
    materialize_document_records(
        db_session,
        org.id,
        sf_grn2,
        {
            "doc_type": "GRN",
            "doc_number_raw": "00092",
            "po_reference_raw": "0042",
            "raw_supplier_name": "Mehta Flow Control Systems Pvt Ltd",
            "lines": [
                {
                    "line_number": 1,
                    "grn_number": "00092",
                    "po_number": "0042",
                    "sku_raw": "BRASS-VALVE-25MM",
                    "event_type": "ACCEPTED",
                    "quantity": "10",
                    "unit_raw": "PCS",
                }
            ],
        },
        commit=True,
    )

    db_session.refresh(case)
    assert case.status == "STALE"
    assert case.is_stale is True
    decisions = db_session.scalars(
        select(Decision).where(Decision.exception_case_id == case.id).order_by(Decision.created_at)
    ).all()
    assert any(
        d.action == "MARK_STALE" and d.previous_status == "RESOLVED_OVERRIDE" for d in decisions
    )
    audits = db_session.scalars(select(AuditEvent).where(AuditEvent.entity_id == case.id)).all()
    assert any(a.event_type == "CASE_MARKED_STALE" for a in audits)

    # Rerunning reconciliation clears the now-satisfied STALE case to MATCHED
    run_reconciliation(db_session, org.id, batch_id=batch.id)
    db_session.refresh(case)
    assert case.status == "MATCHED"
    assert case.is_stale is False
    assert case.known_exposure_amount == Decimal("0.00")


def test_db_conflicting_supplier_names_flagged(db_session: Session) -> None:
    org, _, batch = _setup_org(db_session, slug="edge-conflict")

    sf_po = _add_sf(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="po_c.pdf",
        doc_type="PO",
        checksum="po_c",
    )
    materialize_document_records(
        db_session,
        org.id,
        sf_po,
        {
            "doc_type": "PO",
            "doc_number_raw": "PO-CONF-1",
            "raw_supplier_name": "Aarav Precision Fasteners Pvt Ltd",
            "raw_gstin": "27AABCA1001F1Z2",
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": "SS-BOLT-M8",
                    "quantity": "10",
                    "unit_raw": "PCS",
                    "unit_price": "100.00",
                }
            ],
        },
        commit=True,
    )

    # Invoice presents the same GSTIN 27AABCA1001F1Z2 but a conflicting supplier name!
    sf_inv = _add_sf(
        db_session,
        org_id=org.id,
        batch_id=batch.id,
        filename="inv_c.pdf",
        doc_type="INVOICE",
        checksum="inv_c",
    )
    hdr_inv = materialize_document_records(
        db_session,
        org.id,
        sf_inv,
        {
            "doc_type": "INVOICE",
            "doc_number_raw": "INV-CONF-1",
            "po_reference_raw": "PO-CONF-1",
            "raw_supplier_name": "Zephyr Trading Corporation",
            "raw_gstin": "27AABCA1001F1Z2",
            "doc_date_raw": "2025-11-20",
            "grand_total": "1000.00",
            "lines": [
                {
                    "line_number": 1,
                    "sku_raw": "SS-BOLT-M8",
                    "quantity": "10",
                    "unit_raw": "PCS",
                    "unit_price": "100.00",
                }
            ],
        },
        commit=True,
    )
    inv = db_session.scalar(select(Invoice).where(Invoice.source_header_id == hdr_inv.id))
    assert inv is not None

    run_reconciliation(db_session, org.id, batch_id=batch.id)
    case = db_session.scalar(select(ExceptionCase).where(ExceptionCase.invoice_id == inv.id))
    assert case is not None
    assert case.status == "NEEDS_REVIEW"
    assert (
        "SUPPLIER_CONFLICT" in case.reason_codes_json
        or "SUPPLIER_MISMATCH" in case.reason_codes_json
    )
    assert case.exposure_unknown is True

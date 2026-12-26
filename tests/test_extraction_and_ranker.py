"""Comprehensive tests for upload validation, PDF/OCR extraction, spreadsheets, and SKU ranker."""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal
from pathlib import Path

import pypdf
import pytest
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from backend.app.extraction import (
    PDFExtractionError,
    extract_pdf_layout,
    inspect_spreadsheet,
    is_formula_like,
    neutralize_formula_cell,
    parse_mapped_spreadsheet,
    parse_ocr_payload,
    rank_sku_candidates,
    validate_upload_bytes,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
FILES_DIR = ROOT_DIR / "fixtures" / "files"
TEMPLATES_DIR = ROOT_DIR / "fixtures" / "templates"


def _make_image_bytes(fmt: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=(20, 80, 140)).save(buf, format=fmt)
    return buf.getvalue()


def _make_pdf_bytes(pages_text: list[str], password: str | None = None) -> bytes:
    buf = io.BytesIO()
    if not pages_text:
        writer = pypdf.PdfWriter()
        if password:
            writer.encrypt(password)
        writer.write(buf)
        return buf.getvalue()

    raw_buf = io.BytesIO()
    c = canvas.Canvas(raw_buf, pagesize=A4)
    for page_txt in pages_text:
        y = 780
        for line in page_txt.splitlines():
            c.drawString(50, y, line)
            y -= 18
        c.showPage()
    c.save()
    if not password:
        return raw_buf.getvalue()

    reader = pypdf.PdfReader(io.BytesIO(raw_buf.getvalue()))
    writer = pypdf.PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(password)
    writer.write(buf)
    return buf.getvalue()


def _make_xlsx_with_macro_or_bomb(*, add_macro: bool = False, bomb_bytes: int = 0) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"></Types>',
        )
        zf.writestr("xl/workbook.xml", "<workbook/>")
        if add_macro:
            zf.writestr("xl/vbaProject.bin", b"FAKE_VBA_MACRO_STREAM")
        if bomb_bytes > 0:
            zf.writestr("xl/huge_payload.xml", b"A" * bomb_bytes)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Upload Validators & CSV Formula Injection Neutralization
# ---------------------------------------------------------------------------


def test_validate_upload_bytes_valid_fixtures_and_images() -> None:
    for fname in (
        "01_clean_po_1001.pdf",
        "02_inv_1042.pdf",
        "13_tax_arithmetic_inv.pdf",
        "14_weak_scan.pdf",
    ):
        res = validate_upload_bytes(fname, (FILES_DIR / fname).read_bytes())
        assert res.is_valid is True
        assert res.mime_type == "application/pdf"
        assert res.page_count == 1
        assert res.error_code is None

    xlsx_bytes = (FILES_DIR / "edge_po_and_grn_workbook.xlsx").read_bytes()
    res_xlsx = validate_upload_bytes("edge_po_and_grn_workbook.xlsx", xlsx_bytes)
    assert res_xlsx.is_valid is True
    assert "spreadsheetml" in res_xlsx.mime_type

    for ext, fmt in ((".png", "PNG"), (".jpg", "JPEG"), (".webp", "WEBP")):
        res_img = validate_upload_bytes(f"scan{ext}", _make_image_bytes(fmt))
        assert res_img.is_valid is True


def test_validate_upload_bytes_rejects_empty_oversize_fake_and_encrypted_pdfs() -> None:
    assert validate_upload_bytes("empty.pdf", b"").error_code == "EMPTY_FILE"
    oversize = validate_upload_bytes("big.pdf", b"%PDF-1.4\n" + b"0" * 200, max_bytes=50)
    assert oversize.error_code == "FILE_TOO_LARGE"

    empty_pdf = (FILES_DIR / "edge_empty.pdf").read_bytes()
    res_empty = validate_upload_bytes("edge_empty.pdf", empty_pdf)
    assert res_empty.is_valid is False
    assert res_empty.error_code == "PDF_EMPTY"

    zero_page_pdf = _make_pdf_bytes([])
    res_zero = validate_upload_bytes("zero_pages.pdf", zero_page_pdf)
    assert res_zero.is_valid is False
    assert res_zero.error_code == "PDF_EMPTY"

    fake_pdf = (FILES_DIR / "edge_fake_pdf.pdf").read_bytes()
    res_fake = validate_upload_bytes("edge_fake_pdf.pdf", fake_pdf)
    assert res_fake.is_valid is False
    assert res_fake.error_code == "MAGIC_BYTE_MISMATCH"

    encrypted_pdf = _make_pdf_bytes(["TAX INVOICE\nDocument No: INV-99"], password="secret")
    res_enc = validate_upload_bytes("encrypted.pdf", encrypted_pdf)
    assert res_enc.is_valid is False
    assert res_enc.error_code == "PDF_ENCRYPTED"

    three_page_pdf = _make_pdf_bytes(["Page 1", "Page 2", "Page 3"])
    res_limit = validate_upload_bytes("three.pdf", three_page_pdf, max_pdf_pages=2)
    assert res_limit.is_valid is False
    assert res_limit.error_code == "PDF_PAGE_LIMIT"
    assert res_limit.page_count == 3


def test_validate_upload_bytes_rejects_macros_zip_bomb_and_binary_csv() -> None:
    xlsm_res = validate_upload_bytes("macros.xlsm", b"PK\x03\x04dummy")
    assert xlsm_res.is_valid is False
    assert xlsm_res.error_code == "MACRO_WORKBOOK_REJECTED"

    vba_xlsx = _make_xlsx_with_macro_or_bomb(add_macro=True)
    vba_res = validate_upload_bytes("hidden_macro.xlsx", vba_xlsx)
    assert vba_res.is_valid is False
    assert vba_res.error_code == "MACRO_WORKBOOK_REJECTED"

    bomb_xlsx = _make_xlsx_with_macro_or_bomb(bomb_bytes=200_000)
    bomb_res = validate_upload_bytes(
        "zip_bomb.xlsx",
        bomb_xlsx,
        max_zip_uncompressed_bytes=50_000,
    )
    assert bomb_res.is_valid is False
    assert bomb_res.error_code == "ZIP_BOMB_LIMIT"

    # Binary null bytes and disguised PDF inside .csv
    assert validate_upload_bytes("null.csv", b"a,b\n1,\x002\n").error_code == "INVALID_CSV_BINARY"
    fake_csv = validate_upload_bytes("fake.csv", (FILES_DIR / "01_clean_po_1001.pdf").read_bytes())
    assert fake_csv.error_code == "MAGIC_BYTE_MISMATCH"

    # Valid CP1252 CSV with Windows-1252 smart quote characters
    cp1252_csv = "supplier_name,notes\nMehta Supplies,\u201cApproved\u201d\n".encode("cp1252")
    assert validate_upload_bytes("vendor.csv", cp1252_csv).is_valid is True


def test_formula_neutralization_and_detection() -> None:
    assert neutralize_formula_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
    assert neutralize_formula_cell("+SUM(A1:A2)") == "'+SUM(A1:A2)"
    assert neutralize_formula_cell("-2+3+cmd") == "'-2+3+cmd"
    assert neutralize_formula_cell("@SUM(1+1)") == "'@SUM(1+1)"
    assert neutralize_formula_cell("\t=1+1") == "'\t=1+1"
    assert neutralize_formula_cell("\r=1+1") == "'\r=1+1"
    assert neutralize_formula_cell("0042") == "0042"

    assert is_formula_like("=CMD|'/C calc'!A0") is True
    assert is_formula_like("=SUM(A1:A5)") is True
    assert is_formula_like("+CMD|'/C calc'!A0") is True
    assert is_formula_like("-2+3+cmd|'/C calc'!A0") is True
    assert is_formula_like("@SUM(1+1)*cmd|'/C calc'!A0") is True
    assert is_formula_like("\t=1+1") is True
    assert is_formula_like("-500.00") is False
    assert is_formula_like("0042") is False
    assert is_formula_like("'=SUM(A1)") is False


# ---------------------------------------------------------------------------
# 2. Layout-aware PDF Extraction & Browser OCR Payload Parsing
# ---------------------------------------------------------------------------


def test_extract_pdf_layout_golden_clean_po_and_invoice() -> None:
    po_res = extract_pdf_layout(
        (FILES_DIR / "01_clean_po_1001.pdf").read_bytes(), declared_doc_type="AUTO"
    )
    assert po_res["doc_type"] == "PO"
    assert po_res["needs_ocr"] is False
    assert po_res["weak_ocr"] is False
    assert po_res["raw_supplier_name"] == "Aarav Precision Fasteners Pvt Ltd"
    assert po_res["raw_gstin"] == "27AABCA1001F1Z2"
    assert po_res["doc_number_raw"] == "PO-1001"
    assert po_res["doc_date_raw"] == "2025-10-05"
    assert po_res["po_reference_raw"] == "PO-1001"
    assert po_res["currency"] == "INR"
    assert po_res["subtotal"] == "50000.00"
    assert po_res["grand_total"] == "50000.00"
    assert len(po_res["lines"]) == 1
    line = po_res["lines"][0]
    assert line["sku_raw"] == "SS-BOLT-M8-304"
    assert line["description_raw"] == "Hex Bolt M8x30 SS 304"
    assert line["quantity"] == "100"
    assert line["unit_raw"] == "PCS"
    assert line["unit_price"] == "500.00"
    assert line["line_total"] == "50000.00"
    assert line["source_page"] == 1
    bbox = line["source_bbox_json"]
    assert bbox is not None
    assert 0.0 <= bbox["x0"] < bbox["x1"] <= 1.0
    assert 0.0 <= bbox["y0"] < bbox["y1"] <= 1.0

    inv_res = extract_pdf_layout(
        (FILES_DIR / "02_inv_1042.pdf").read_bytes(), declared_doc_type="AUTO"
    )
    assert inv_res["doc_type"] == "INVOICE"
    assert inv_res["raw_supplier_name"] == "Mehta Flow Control Systems Pvt Ltd"
    assert inv_res["raw_gstin"] == "24AABCM1042D1Z9"
    assert inv_res["doc_number_raw"] == "MFC/25-26/042"
    assert inv_res["po_reference_raw"] == "PO-1042"
    assert inv_res["lines"][0]["sku_raw"] == "BRASS-VALVE-25MM"
    # Verify normalized 0..1 word boxes on page
    for word in inv_res["pages"][0]["words"]:
        assert 0.0 <= word["x0"] <= word["x1"] <= 1.0
        assert 0.0 <= word["y0"] <= word["y1"] <= 1.0


def test_extract_pdf_layout_tax_arithmetic_and_leading_zeros() -> None:
    tax_res = extract_pdf_layout(
        (FILES_DIR / "13_tax_arithmetic_inv.pdf").read_bytes(), declared_doc_type="AUTO"
    )
    assert tax_res["doc_type"] == "INVOICE"
    assert tax_res["doc_number_raw"] == "TAX/25-26/013"
    assert tax_res["subtotal"] == "10000.00"
    assert tax_res["cgst_amount"] == "900.00"
    assert tax_res["sgst_amount"] == "900.00"
    assert tax_res["igst_amount"] == "0.00"
    assert tax_res["stated_tax_total"] == "1800.00"
    # Preserves exact stated grand_total (11900.00) instead of overwriting with 11800.00
    assert tax_res["grand_total"] == "11900.00"
    assert tax_res["lines"][0]["sku_raw"] == "SS-WASHER-10"

    # Leading-zero doc_number_raw & CREDIT_NOTE auto-detection
    cn_pdf = _make_pdf_bytes(
        [
            "CREDIT NOTE",
            "Supplier: Kiran Fasteners Pvt Ltd",
            "GSTIN: 27AABCK1001A1Z9",
            "Document No: 00042",
            "PO Reference: 0042",
            "Date: 2025-11-22",
            "Currency: INR",
            "Subtotal: 500.00",
            "Grand Total: 500.00",
        ]
    )
    cn_res = extract_pdf_layout(cn_pdf, declared_doc_type="AUTO")
    assert cn_res["doc_type"] == "CREDIT_NOTE"
    assert cn_res["doc_number_raw"] == "00042"
    assert cn_res["po_reference_raw"] == "0042"


def test_extract_pdf_layout_weak_scan_and_malformed_pdfs() -> None:
    weak_res = extract_pdf_layout(
        (FILES_DIR / "14_weak_scan.pdf").read_bytes(), declared_doc_type="AUTO"
    )
    assert weak_res["needs_ocr"] is True
    assert weak_res["extracted_char_count"] < 25
    assert weak_res["grand_total"] is None
    assert weak_res["subtotal"] is None
    assert weak_res["lines"] == []

    for fname, expected_code in (
        ("edge_empty.pdf", "PDF_EMPTY"),
        ("edge_fake_pdf.pdf", "MAGIC_BYTE_MISMATCH"),
    ):
        with pytest.raises(PDFExtractionError) as exc_info:
            extract_pdf_layout((FILES_DIR / fname).read_bytes())
        assert exc_info.value.error_code == expected_code

    enc_pdf = _make_pdf_bytes(["TAX INVOICE\nDocument No: INV-1"], password="pw")
    with pytest.raises(PDFExtractionError) as exc_info:
        extract_pdf_layout(enc_pdf)
    assert exc_info.value.error_code == "PDF_ENCRYPTED"


def test_parse_ocr_payload_weak_vs_clean() -> None:
    weak_pages = [
        {
            "page": 1,
            "width": 1200,
            "height": 900,
            "confidence": 69.0,
            "text": (
                "TAX INVOICE (SCANNED COPY)\n"
                "Supplier: Deccan Industrial Seals LLP\n"
                "GSTIN: 27AABCD4321E1Z5\n"
                "Invoice No: INV-00B8 / 2025-26   (faded ink)\n"
                "PO Reference: PO-1088\n"
                "Date: 14-11-2025   Currency: INR\n"
                "1  SEAL-NIT-40  Nitrile Oil Seal 40mm  50  PCS  200.00  10000.00\n"
                "Subtotal: 10000.00   IGST 18%: 1800.00   Grand Total: 118?0.00"
            ),
        }
    ]
    weak_parsed = parse_ocr_payload(weak_pages, declared_doc_type="AUTO")
    assert weak_parsed["doc_type"] == "INVOICE"
    assert weak_parsed["weak_ocr"] is True
    assert weak_parsed["raw_supplier_name"] == "Deccan Industrial Seals LLP"
    assert weak_parsed["doc_number_raw"] == "INV-00B8 / 2025-26"
    assert weak_parsed["po_reference_raw"] == "PO-1088"
    assert weak_parsed["doc_date_iso"] == "2025-11-14"
    assert weak_parsed["subtotal"] == "10000.00"
    assert weak_parsed["igst_amount"] == "1800.00"
    assert weak_parsed["stated_tax_total"] == "1800.00"
    # Never guesses "118?0.00" as 11800.00 or 1180.00
    assert weak_parsed["grand_total"] is None
    assert len(weak_parsed["lines"]) == 1
    assert weak_parsed["lines"][0]["sku_raw"] == "SEAL-NIT-40"

    clean_pages = [
        {
            "page": 1,
            "width": 1000,
            "height": 1000,
            "words": [
                {"text": "TAX", "x0": 50, "y0": 40, "x1": 90, "y1": 60, "confidence": 0.96},
                {"text": "INVOICE", "x0": 100, "y0": 40, "x1": 180, "y1": 60, "confidence": 0.95},
                {"text": "Supplier:", "x0": 50, "y0": 90, "x1": 120, "y1": 110, "confidence": 0.94},
                {"text": "Deccan", "x0": 130, "y0": 90, "x1": 200, "y1": 110, "confidence": 0.93},
                {"text": "Seals", "x0": 210, "y0": 90, "x1": 260, "y1": 110, "confidence": 0.94},
                {"text": "Invoice", "x0": 50, "y0": 130, "x1": 110, "y1": 150, "confidence": 0.92},
                {"text": "No:", "x0": 115, "y0": 130, "x1": 140, "y1": 150, "confidence": 0.92},
                {"text": "INV-0088", "x0": 150, "y0": 130, "x1": 240, "y1": 150, "conf": 0.93},
                {"text": "Grand", "x0": 50, "y0": 300, "x1": 110, "y1": 320, "confidence": 0.95},
                {"text": "Total:", "x0": 115, "y0": 300, "x1": 170, "y1": 320, "confidence": 0.95},
                {"text": "11800.00", "x0": 240, "y0": 300, "x1": 340, "y1": 320, "conf": 0.94},
            ],
        }
    ]
    clean_parsed = parse_ocr_payload(clean_pages, declared_doc_type="AUTO")
    assert clean_parsed["weak_ocr"] is False
    assert clean_parsed["doc_number_raw"] == "INV-0088"
    assert clean_parsed["grand_total"] == "11800.00"
    assert clean_parsed["source_bbox_json"] is not None


# ---------------------------------------------------------------------------
# 3. Safe Spreadsheet Inspection & Mapped Extraction
# ---------------------------------------------------------------------------


def test_spreadsheet_edge_workbook_leading_zeros_and_formula_detection() -> None:
    xlsx_bytes = (FILES_DIR / "edge_po_and_grn_workbook.xlsx").read_bytes()
    insp = inspect_spreadsheet("edge_po_and_grn_workbook.xlsx", xlsx_bytes)

    assert insp["sheet_names"] == ["Purchase_Orders", "GRN_Receipts"]
    assert insp["suggested_header_row"] == 1
    assert len(insp["preview_rows"]) <= 10
    # Leading zero "0042" preserved as str
    assert insp["preview_rows"][1][0] == "0042"
    assert isinstance(insp["preview_rows"][1][0], str)
    # Formula cell =CMD|'/C calc'!A0 detected without executing
    assert any(
        "=CMD" in w["formula"] and w["sheet"] == "GRN_Receipts"
        for w in insp["formula_warnings"]
    )

    po_docs = parse_mapped_spreadsheet(
        "edge_po_and_grn_workbook.xlsx",
        xlsx_bytes,
        sheet_name="Purchase_Orders",
        header_row=1,
        doc_type="PO",
        column_map=insp["sheets"]["Purchase_Orders"]["column_map"],
    )
    assert len(po_docs) == 1
    assert po_docs[0]["doc_number_raw"] == "0042"
    assert po_docs[0]["source_sheet"] == "Purchase_Orders"
    assert po_docs[0]["source_row"] == 2
    assert Decimal(po_docs[0]["lines"][0]["quantity"]) == Decimal("50")
    assert Decimal(po_docs[0]["lines"][0]["unit_price"]) == Decimal("500.00")

    grn_docs = parse_mapped_spreadsheet(
        "edge_po_and_grn_workbook.xlsx",
        xlsx_bytes,
        sheet_name="GRN_Receipts",
        header_row=1,
        doc_type="GRN",
        column_map=insp["sheets"]["GRN_Receipts"]["column_map"],
    )
    assert len(grn_docs) == 2
    assert grn_docs[0]["doc_number_raw"] == "00091"
    assert grn_docs[0]["po_reference_raw"] == "0042"
    assert grn_docs[0]["source_row"] == 2
    assert grn_docs[1]["doc_number_raw"] == "00092"
    assert grn_docs[1]["raw_supplier_name"] is None
    assert len(grn_docs[1]["formula_warnings"]) == 1
    assert grn_docs[1]["lines"][0]["needs_confirmation"] is True


def test_spreadsheet_csv_grouping_warnings_and_no_zero_substitution() -> None:
    csv_text = (
        "po_number,supplier_name,sku,quantity,unit,expected_rate,po_date\n"
        "0042,Aarav Fasteners,SS-BOLT-M8-304,100,PCS,500.00,2025-10-05\n"
        "0042,Aarav Fasteners,SS-NUT-M8-304,BAD_QTY,,N/A,05/06/2025\n"
        "0043,Mehta Flow,BRASS-VALVE-25MM,50,PCS,400.00,2025-10-06\n"
    ).encode("utf-8-sig")

    insp = inspect_spreadsheet("multi_po.csv", csv_text)
    assert insp["suggested_doc_type"] == "PO"
    assert len(insp["decimal_warnings"]) >= 1
    assert len(insp["date_warnings"]) >= 1

    docs = parse_mapped_spreadsheet(
        "multi_po.csv",
        csv_text,
        sheet_name="CSV",
        header_row=1,
        doc_type="PO",
        column_map=insp["column_map"],
    )
    assert len(docs) == 2
    assert docs[0]["doc_number_raw"] == "0042"
    assert len(docs[0]["lines"]) == 2
    bad_line = docs[0]["lines"][1]
    # Never substitutes 0 for invalid/missing amounts
    assert bad_line["quantity"] is None
    assert bad_line["unit_price"] is None
    assert bad_line["unit_raw"] is None
    assert bad_line["needs_confirmation"] is True
    assert any(w["code"] == "MISSING_UNIT" for w in docs[0]["unit_warnings"])
    assert any(w["code"] == "INVALID_DECIMAL" for w in docs[0]["decimal_warnings"])
    assert any(w["code"] == "AMBIGUOUS_DATE" for w in docs[0]["date_warnings"])

    with pytest.raises(ValueError, match="max_rows"):
        parse_mapped_spreadsheet(
            "multi_po.csv",
            csv_text,
            sheet_name="CSV",
            header_row=1,
            doc_type="PO",
            column_map=insp["column_map"],
            max_rows=2,
        )

    # Also verify golden CSV template parses cleanly
    tmpl_bytes = (TEMPLATES_DIR / "template_supplier_invoices.csv").read_bytes()
    tmpl_insp = inspect_spreadsheet("template_supplier_invoices.csv", tmpl_bytes)
    tmpl_docs = parse_mapped_spreadsheet(
        "template_supplier_invoices.csv",
        tmpl_bytes,
        sheet_name="CSV",
        header_row=1,
        doc_type="INVOICE",
        column_map=tmpl_insp["column_map"],
    )
    assert len(tmpl_docs) == 1
    assert tmpl_docs[0]["doc_number_raw"] == "MFC/25-26/042"
    assert tmpl_docs[0]["grand_total"] == "50000.00"


# ---------------------------------------------------------------------------
# 4. TF-IDF Char N-gram SKU Ranker & Hard Negatives
# ---------------------------------------------------------------------------


def test_sku_ranker_exact_alias_and_hard_negatives() -> None:
    po_lines = [
        {
            "id": "l_8mm_304",
            "sku_norm": "SS-BOLT-M8-304",
            "description": "Hex Bolt M8x30 SS 304",
            "unit_norm": "PCS",
            "attributes_json": {},
        },
        {
            "id": "l_8mm_316",
            "sku_norm": "SS-BOLT-M8-316",
            "description": "Hex Bolt M8x30 SS 316",
            "unit_norm": "PCS",
            "attributes_json": {},
        },
        {
            "id": "l_10mm_304",
            "sku_norm": "FAST-M10-304",
            "description": "Hex Bolt M10x40 SS 304",
            "unit_norm": "PCS",
            "attributes_json": {},
        },
        {
            "id": "l_10mm_box",
            "sku_norm": "FAST-M10-304-BOX",
            "description": "Hex Bolt M10x40 SS 304 Box",
            "unit_norm": "BOX",
            "attributes_json": {},
        },
        {
            "id": "l_w8",
            "sku_norm": "SS-WASHER-8MM",
            "description": "Flat Washer 8mm SS 304",
            "unit_norm": "PCS",
            "attributes_json": {},
        },
        {
            "id": "l_w10",
            "sku_norm": "SS-WASHER-10MM",
            "description": "Flat Washer 10mm SS 304",
            "unit_norm": "PCS",
            "attributes_json": {},
        },
    ]

    # Exact match
    exact = rank_sku_candidates(
        "SS-BOLT-M8-304", "Hex Bolt M8x30 SS 304", "PCS", po_lines, top_k=3
    )
    assert exact[0]["purchase_order_line_id"] == "l_8mm_304"
    assert exact[0]["method"] == "exact"
    assert exact[0]["score"] == 1.0
    assert exact[0]["attribute_compatible"] is True

    # Supplier alias + grade hard negative (304 vs 316) & thread hard negative (M8 vs M10)
    alias_304 = rank_sku_candidates(
        "VND-HEX-M10-SS",
        "Hex Bolt M10x40 Stainless 304",
        "PCS",
        po_lines,
        top_k=len(po_lines),
    )
    assert alias_304[0]["purchase_order_line_id"] == "l_10mm_304"
    assert alias_304[0]["attribute_compatible"] is True
    by_id = {c["purchase_order_line_id"]: c for c in alias_304}
    assert by_id["l_8mm_304"]["attribute_compatible"] is False
    assert by_id["l_8mm_316"]["attribute_compatible"] is False
    assert by_id["l_10mm_box"]["attribute_compatible"] is False

    # 304 vs 316 grade hard negative when SKU looks closer to 304 except grade 316
    grade_hn = rank_sku_candidates(
        "VND-BOLT-M8-316", "Hex Bolt M8x30 SS 316", "PCS", po_lines, top_k=3
    )
    assert grade_hn[0]["purchase_order_line_id"] == "l_8mm_316"
    assert grade_hn[0]["attribute_compatible"] is True
    hn_304 = next(c for c in grade_hn if c["purchase_order_line_id"] == "l_8mm_304")
    assert hn_304["attribute_compatible"] is False
    assert grade_hn[0]["score"] > hn_304["score"]

    # 8mm vs 10mm dimension hard negative
    dim_hn = rank_sku_candidates(
        "IND-WASH-8", "Flat Washer 8mm SS 304", "PCS", po_lines, top_k=3
    )
    assert dim_hn[0]["purchase_order_line_id"] == "l_w8"
    assert dim_hn[0]["attribute_compatible"] is True
    hn_10 = next(c for c in dim_hn if c["purchase_order_line_id"] == "l_w10")
    assert hn_10["attribute_compatible"] is False

    # BOX vs PCS pack/unit hard negative
    unit_hn = rank_sku_candidates(
        "FAST-M10-304", "Hex Bolt M10x40 SS 304", "BOX", po_lines, top_k=3
    )
    assert unit_hn[0]["purchase_order_line_id"] == "l_10mm_box"
    assert unit_hn[0]["attribute_compatible"] is True
    hn_pcs = next(c for c in unit_hn if c["purchase_order_line_id"] == "l_10mm_304")
    assert hn_pcs["attribute_compatible"] is False
    assert unit_hn[0]["score"] > hn_pcs["score"]

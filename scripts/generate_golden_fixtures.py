"""Generate original fictional golden acceptance fixtures (PDF, CSV, XLSX, PNG, and expected JSON).

Run:
    python scripts/generate_golden_fixtures.py
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
FILES_DIR = FIXTURES_DIR / "files"
TEMPLATES_DIR = FIXTURES_DIR / "templates"


def _draw_pdf_document(
    output_path: Path,
    *,
    title: str,
    doc_number: str,
    doc_date: str,
    supplier_name: str,
    supplier_gstin: str,
    buyer_name: str,
    po_ref: str | None,
    currency: str,
    lines: list[dict[str, str]],
    subtotal: str,
    cgst: str = "0.00",
    sgst: str = "0.00",
    igst: str = "0.00",
    other_charges: str = "0.00",
    grand_total: str = "0.00",
    notes: str = "",
    reexport_tag: str = "",
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(output_path), pagesize=A4)
    width, height = A4
    c.setTitle(f"{title} {doc_number} {reexport_tag}".strip())

    # Header band
    c.setFillColor(colors.HexColor("#10213B"))
    c.setFont("Helvetica-Bold", 16)
    c.drawString(20 * mm, height - 22 * mm, title)
    c.setFont("Helvetica", 10)
    c.setFillColor(colors.HexColor("#50617A"))
    c.drawString(20 * mm, height - 28 * mm, f"Supplier: {supplier_name}")
    c.drawString(20 * mm, height - 33 * mm, f"GSTIN: {supplier_gstin}")
    c.drawString(20 * mm, height - 38 * mm, f"Buyer: {buyer_name}")

    # Metadata block right
    c.setFillColor(colors.HexColor("#10213B"))
    c.setFont("Helvetica-Bold", 10)
    c.drawRightString(width - 20 * mm, height - 22 * mm, f"Document No: {doc_number}")
    c.setFont("Helvetica", 10)
    c.drawRightString(width - 20 * mm, height - 28 * mm, f"Date: {doc_date}")
    if po_ref:
        c.drawRightString(width - 20 * mm, height - 33 * mm, f"PO Reference: {po_ref}")
    c.drawRightString(width - 20 * mm, height - 38 * mm, f"Currency: {currency}")

    # Table header
    y = height - 52 * mm
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.line(20 * mm, y + 4 * mm, width - 20 * mm, y + 4 * mm)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(20 * mm, y, "Line")
    c.drawString(32 * mm, y, "SKU")
    c.drawString(65 * mm, y, "Description")
    c.drawRightString(132 * mm, y, "Qty")
    c.drawString(136 * mm, y, "Unit")
    c.drawRightString(162 * mm, y, "Rate")
    c.drawRightString(width - 20 * mm, y, "Amount")
    c.line(20 * mm, y - 3 * mm, width - 20 * mm, y - 3 * mm)

    y -= 9 * mm
    c.setFont("Helvetica", 9)
    for idx, line in enumerate(lines, start=1):
        c.drawString(20 * mm, y, str(idx))
        c.drawString(32 * mm, y, line["sku"])
        c.drawString(65 * mm, y, line["description"][:34])
        c.drawRightString(132 * mm, y, line["qty"])
        c.drawString(136 * mm, y, line["unit"])
        c.drawRightString(162 * mm, y, line["rate"])
        c.drawRightString(width - 20 * mm, y, line["amount"])
        y -= 7 * mm

    # Summary block
    y -= 6 * mm
    c.line(115 * mm, y + 4 * mm, width - 20 * mm, y + 4 * mm)
    c.setFont("Helvetica", 9)
    for label, val in [
        ("Subtotal", subtotal),
        ("CGST", cgst),
        ("SGST", sgst),
        ("IGST", igst),
        ("Other Charges", other_charges),
    ]:
        c.drawString(120 * mm, y, label)
        c.drawRightString(width - 20 * mm, y, val)
        y -= 5.5 * mm

    c.setFont("Helvetica-Bold", 11)
    c.drawString(120 * mm, y - 1 * mm, f"Grand Total ({currency})")
    c.drawRightString(width - 20 * mm, y - 1 * mm, grand_total)

    if notes:
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.HexColor("#50617A"))
        c.drawString(20 * mm, 24 * mm, f"Notes: {notes}")
    if reexport_tag:
        c.setFont("Helvetica", 7)
        c.drawString(20 * mm, 18 * mm, f"Export Marker: {reexport_tag}")

    c.showPage()
    c.save()


def _write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        writer.writerows(rows)


def _write_xlsx(path: Path, sheets: dict[str, list[list[str | int | float]]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        assert ws is not None
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    wb.save(path)


def _create_weak_scan_image_and_pdf(img_path: Path, pdf_path: Path) -> None:
    img_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1200, 900), color=(244, 243, 238))
    draw = ImageDraw.Draw(img)
    lines = [
        "TAX INVOICE (SCANNED COPY)",
        "Supplier: Deccan Industrial Seals LLP",
        "GSTIN: 27AABCD4321E1Z5",
        "Invoice No: INV-00B8 / 2025-26   (faded ink)",
        "PO Reference: PO-1088",
        "Date: 14-11-2025   Currency: INR",
        "1  SEAL-NIT-40  Nitrile Oil Seal 40mm  50  PCS  200.00  10000.00",
        "Subtotal: 10000.00   IGST 18%: 1800.00   Grand Total: 118?0.00",
    ]
    y = 70
    for idx, text_line in enumerate(lines):
        # Simulate slight scan skew & contrast variation
        color = (75, 78, 84) if idx in (3, 7) else (28, 34, 46)
        draw.text((70, y), text_line, fill=color)
        y += 75

    blurred = img.filter(ImageFilter.GaussianBlur(radius=1.3))
    blurred.save(img_path, format="PNG")

    # Also embed as scanned image-only PDF (no text layer!)
    c = canvas.Canvas(str(pdf_path), pagesize=A4)
    buf = io.BytesIO()
    blurred.save(buf, format="PNG")
    buf.seek(0)
    from reportlab.lib.utils import ImageReader

    c.drawImage(ImageReader(buf), 10 * mm, 60 * mm, width=190 * mm, height=142 * mm)
    c.showPage()
    c.save()


def generate_all() -> None:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Clean Match (PO-1001)
    _draw_pdf_document(
        FILES_DIR / "01_clean_po_1001.pdf",
        title="PURCHASE ORDER",
        doc_number="PO-1001",
        doc_date="2025-10-05",
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        supplier_gstin="27AABCA1001F1Z2",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-1001",
        currency="INR",
        lines=[
            {
                "sku": "SS-BOLT-M8-304",
                "description": "Hex Bolt M8x30 SS 304",
                "qty": "100",
                "unit": "PCS",
                "rate": "500.00",
                "amount": "50000.00",
            }
        ],
        subtotal="50000.00",
        grand_total="50000.00",
    )
    _write_csv(
        FILES_DIR / "01_clean_grn_1001.csv",
        ["grn_number", "po_number", "supplier_name", "sku", "event_type", "quantity", "unit", "event_date"],
        [["GRN-1001", "PO-1001", "Aarav Precision Fasteners Pvt Ltd", "SS-BOLT-M8-304", "ACCEPTED", "100", "PCS", "2025-10-12"]],
    )
    _draw_pdf_document(
        FILES_DIR / "01_clean_inv_1001.pdf",
        title="TAX INVOICE",
        doc_number="APF/25-26/001",
        doc_date="2025-10-14",
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        supplier_gstin="27AABCA1001F1Z2",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-1001",
        currency="INR",
        lines=[
            {
                "sku": "SS-BOLT-M8-304",
                "description": "Hex Bolt M8x30 SS 304",
                "qty": "100",
                "unit": "PCS",
                "rate": "500.00",
                "amount": "50000.00",
            }
        ],
        subtotal="50000.00",
        grand_total="50000.00",
    )

    # 2 & 3. Partial delivery PO-1042 + Later receipt
    _draw_pdf_document(
        FILES_DIR / "02_po_1042.pdf",
        title="PURCHASE ORDER",
        doc_number="PO-1042",
        doc_date="2025-11-01",
        supplier_name="Mehta Flow Control Systems Pvt Ltd",
        supplier_gstin="24AABCM1042D1Z9",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-1042",
        currency="INR",
        lines=[
            {
                "sku": "BRASS-VALVE-25MM",
                "description": "Forged Brass Ball Valve 25mm",
                "qty": "100",
                "unit": "PCS",
                "rate": "500.00",
                "amount": "50000.00",
            }
        ],
        subtotal="50000.00",
        grand_total="50000.00",
    )
    _write_csv(
        FILES_DIR / "02_grn_1042_part1.csv",
        ["grn_number", "po_number", "supplier_name", "sku", "event_type", "quantity", "unit", "event_date"],
        [["GRN-1042-A", "PO-1042", "Mehta Flow Control Systems Pvt Ltd", "BRASS-VALVE-25MM", "ACCEPTED", "80", "PCS", "2025-11-08"]],
    )
    _write_csv(
        FILES_DIR / "03_grn_1042_part2.csv",
        ["grn_number", "po_number", "supplier_name", "sku", "event_type", "quantity", "unit", "event_date"],
        [["GRN-1042-B", "PO-1042", "Mehta Flow Control Systems Pvt Ltd", "BRASS-VALVE-25MM", "ACCEPTED", "20", "PCS", "2025-11-18"]],
    )
    _draw_pdf_document(
        FILES_DIR / "02_inv_1042.pdf",
        title="TAX INVOICE",
        doc_number="MFC/25-26/042",
        doc_date="2025-11-10",
        supplier_name="Mehta Flow Control Systems Pvt Ltd",
        supplier_gstin="24AABCM1042D1Z9",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-1042",
        currency="INR",
        lines=[
            {
                "sku": "BRASS-VALVE-25MM",
                "description": "Forged Brass Ball Valve 25mm",
                "qty": "100",
                "unit": "PCS",
                "rate": "500.00",
                "amount": "50000.00",
            }
        ],
        subtotal="50000.00",
        grand_total="50000.00",
    )

    # 7. Replay: Exact same invoice re-exported PDF under new filename
    _draw_pdf_document(
        FILES_DIR / "07_replay_inv_1042_reexport.pdf",
        title="TAX INVOICE",
        doc_number="MFC/25-26/042",
        doc_date="2025-11-10",
        supplier_name="Mehta Flow Control Systems Pvt Ltd",
        supplier_gstin="24AABCM1042D1Z9",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-1042",
        currency="INR",
        lines=[
            {
                "sku": "BRASS-VALVE-25MM",
                "description": "Forged Brass Ball Valve 25mm",
                "qty": "100",
                "unit": "PCS",
                "rate": "500.00",
                "amount": "50000.00",
            }
        ],
        subtotal="50000.00",
        grand_total="50000.00",
        reexport_tag="Resaved PDF copy v2",
    )

    # 4. Price mismatch & 5. Overlap
    _draw_pdf_document(
        FILES_DIR / "04_price_mismatch_inv.pdf",
        title="TAX INVOICE",
        doc_number="APF/25-26/004",
        doc_date="2025-11-12",
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        supplier_gstin="27AABCA1001F1Z2",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-1004",
        currency="INR",
        lines=[
            {
                "sku": "SS-NUT-M10-316",
                "description": "Lock Nut M10 SS 316",
                "qty": "100",
                "unit": "PCS",
                "rate": "520.00",
                "amount": "52000.00",
            }
        ],
        subtotal="52000.00",
        grand_total="52000.00",
    )

    # 8. Similar amounts across different vendors
    _draw_pdf_document(
        FILES_DIR / "08_vendor_a_inv.pdf",
        title="TAX INVOICE",
        doc_number="INV-2026-009",
        doc_date="2025-11-15",
        supplier_name="Bharat Fasteners Pvt Ltd",
        supplier_gstin="27AABCB2009C1Z1",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-2009A",
        currency="INR",
        lines=[
            {"sku": "BF-10", "description": "Anchor Fastener 10mm", "qty": "100", "unit": "PCS", "rate": "500.00", "amount": "50000.00"}
        ],
        subtotal="50000.00",
        grand_total="50000.00",
    )
    _draw_pdf_document(
        FILES_DIR / "08_vendor_b_inv.pdf",
        title="TAX INVOICE",
        doc_number="INV-2026-009",
        doc_date="2025-11-15",
        supplier_name="Kaveri Industrial Supplies",
        supplier_gstin="29AABCK3009K1Z4",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-2009B",
        currency="INR",
        lines=[
            {"sku": "KI-10", "description": "Copper Lug 10mm", "qty": "100", "unit": "PCS", "rate": "500.00", "amount": "50000.00"}
        ],
        subtotal="50000.00",
        grand_total="50000.00",
    )

    # 13. Tax arithmetic mismatch
    _draw_pdf_document(
        FILES_DIR / "13_tax_arithmetic_inv.pdf",
        title="TAX INVOICE",
        doc_number="TAX/25-26/013",
        doc_date="2025-11-19",
        supplier_name="Aarav Precision Fasteners Pvt Ltd",
        supplier_gstin="27AABCA1001F1Z2",
        buyer_name="Kiran Engineering Distributors Pvt Ltd",
        po_ref="PO-1013",
        currency="INR",
        lines=[
            {"sku": "SS-WASHER-10", "description": "Flat Washer 10mm", "qty": "100", "unit": "PCS", "rate": "100.00", "amount": "10000.00"}
        ],
        subtotal="10000.00",
        cgst="900.00",
        sgst="900.00",
        grand_total="11900.00",
    )

    # 14. Weak scan image & scanned PDF
    _create_weak_scan_image_and_pdf(
        FILES_DIR / "14_weak_scan.png",
        FILES_DIR / "14_weak_scan.pdf",
    )

    # Spreadsheet XLSX with leading zeros & formula-like cell edge case
    _write_xlsx(
        FILES_DIR / "edge_po_and_grn_workbook.xlsx",
        {
            "Purchase_Orders": [
                ["po_number", "supplier_name", "sku", "description", "quantity", "unit", "unit_price", "currency"],
                ["0042", "Mehta Flow Control Systems Pvt Ltd", "BRASS-VALVE-25MM", "Forged Brass Ball Valve 25mm", 50, "PCS", 500, "INR"],
            ],
            "GRN_Receipts": [
                ["grn_number", "po_number", "supplier_name", "sku", "event_type", "quantity", "unit", "event_date"],
                ["00091", "0042", "Mehta Flow Control Systems Pvt Ltd", "BRASS-VALVE-25MM", "ACCEPTED", 50, "PCS", "2025-11-20"],
                ["00092", "0042", "=CMD|'/C calc'!A0", "BRASS-VALVE-25MM", "RETURNED", 5, "PCS", "2025-11-21"],
            ],
        },
    )

    # Malformed & empty files for rejection tests
    (FILES_DIR / "edge_empty.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    (FILES_DIR / "edge_fake_pdf.pdf").write_bytes(b"THIS IS NOT A REAL PDF BINARY FILE")

    # Downloadable CSV Templates
    _write_csv(
        TEMPLATES_DIR / "template_purchase_orders.csv",
        ["po_number", "supplier_name", "gstin", "sku", "description", "quantity", "unit", "expected_rate", "currency", "po_date"],
        [["PO-1042", "Mehta Flow Control Systems Pvt Ltd", "24AABCM1042D1Z9", "BRASS-VALVE-25MM", "Forged Brass Ball Valve 25mm", "100", "PCS", "500.00", "INR", "2025-11-01"]],
    )
    _write_csv(
        TEMPLATES_DIR / "template_grn_receipts.csv",
        ["grn_number", "po_number", "supplier_name", "sku", "event_type", "quantity", "unit", "event_date"],
        [["GRN-1042-A", "PO-1042", "Mehta Flow Control Systems Pvt Ltd", "BRASS-VALVE-25MM", "ACCEPTED", "80", "PCS", "2025-11-08"]],
    )
    _write_csv(
        TEMPLATES_DIR / "template_supplier_invoices.csv",
        ["invoice_number", "po_number", "supplier_name", "gstin", "invoice_date", "sku", "description", "quantity", "unit", "unit_price", "tax_amount", "grand_total", "currency"],
        [["MFC/25-26/042", "PO-1042", "Mehta Flow Control Systems Pvt Ltd", "24AABCM1042D1Z9", "2025-11-10", "BRASS-VALVE-25MM", "Forged Brass Ball Valve 25mm", "100", "PCS", "500.00", "0.00", "50000.00", "INR"]],
    )

    # Machine-readable expected results for all 16 golden scenarios
    expected = {
        "currency": "INR",
        "scenarios": [
            {
                "id": "01_clean_match",
                "name": "Clean match",
                "po": {"number": "PO-1001", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [{"qty": "100", "type": "ACCEPTED"}],
                "invoice": {"number": "APF/25-26/001", "qty": "100", "rate": "500.00", "unit": "PCS", "grand_total": "50000.00"},
                "expected": {
                    "status": "MATCHED",
                    "unsupported_qty": "0.00",
                    "qty_exposure": "0.00",
                    "rate_exposure": "0.00",
                    "known_exposure": "0.00",
                    "exposure_unknown": False,
                    "reason_codes": [],
                },
            },
            {
                "id": "02_partial_delivery",
                "name": "Partial delivery",
                "po": {"number": "PO-1042", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [{"qty": "80", "type": "ACCEPTED"}],
                "invoice": {"number": "MFC/25-26/042", "qty": "100", "rate": "500.00", "unit": "PCS", "grand_total": "50000.00"},
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "unsupported_qty": "20.00",
                    "qty_exposure": "10000.00",
                    "rate_exposure": "0.00",
                    "known_exposure": "10000.00",
                    "exposure_unknown": False,
                    "reason_codes": ["PARTIAL_DELIVERY"],
                },
            },
            {
                "id": "03_later_receipt",
                "name": "Later receipt + double rerun idempotency",
                "base_scenario": "02_partial_delivery",
                "added_receipt": {"qty": "20", "type": "ACCEPTED"},
                "reruns": 2,
                "expected": {
                    "status": "MATCHED",
                    "unsupported_qty": "0.00",
                    "known_exposure": "0.00",
                    "allocated_qty": "100.00",
                    "no_double_allocation": True,
                },
            },
            {
                "id": "04_price_mismatch",
                "name": "Price mismatch",
                "po": {"number": "PO-1004", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [{"qty": "100", "type": "ACCEPTED"}],
                "invoice": {"number": "APF/25-26/004", "qty": "100", "rate": "520.00", "unit": "PCS", "grand_total": "52000.00"},
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "unsupported_qty": "0.00",
                    "qty_exposure": "0.00",
                    "rate_exposure": "2000.00",
                    "known_exposure": "2000.00",
                    "reason_codes": ["PRICE_MISMATCH"],
                },
            },
            {
                "id": "05_overlap",
                "name": "Overlap quantity + price variance",
                "po": {"number": "PO-1005", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [{"qty": "80", "type": "ACCEPTED"}],
                "invoice": {"number": "APF/25-26/005", "qty": "100", "rate": "520.00", "unit": "PCS", "grand_total": "52000.00"},
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "supported_qty": "80.00",
                    "unsupported_qty": "20.00",
                    "qty_exposure": "10400.00",
                    "rate_exposure": "1600.00",
                    "known_exposure": "12000.00",
                    "reason_codes": ["PARTIAL_DELIVERY", "PRICE_MISMATCH"],
                },
            },
            {
                "id": "06_prior_invoice",
                "name": "Prior invoice capacity consumption",
                "po": {"number": "PO-1006", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [{"qty": "100", "type": "ACCEPTED"}],
                "prior_invoice": {"number": "APF/25-26/006A", "qty": "60", "rate": "500.00"},
                "invoice": {"number": "APF/25-26/006B", "qty": "50", "rate": "500.00", "unit": "PCS", "grand_total": "25000.00"},
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "previously_billed_qty": "60.00",
                    "available_qty": "40.00",
                    "unsupported_qty": "10.00",
                    "qty_exposure": "5000.00",
                    "known_exposure": "5000.00",
                    "reason_codes": ["OVER_BILLED_CAPACITY"],
                },
            },
            {
                "id": "07_replay",
                "name": "Replay duplicate detection",
                "expected": {
                    "duplicate_status": "CONFIRMED_BUSINESS_DUPLICATE",
                    "allocated_qty": "0.00",
                    "known_exposure": "0.00",
                    "reason_codes": ["CONFIRMED_DUPLICATE"],
                },
            },
            {
                "id": "08_similar_amounts",
                "name": "Different vendors same amount and invoice number",
                "expected": {
                    "cross_vendor_duplicate": False,
                    "both_unique": True,
                },
            },
            {
                "id": "09_unit_ambiguity",
                "name": "Unit ambiguity (PCS vs CTN)",
                "po": {"number": "PO-1009", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [{"qty": "100", "type": "ACCEPTED", "unit": "PCS"}],
                "invoice": {"number": "UNIT/25-26/009", "qty": "10", "rate": "5000.00", "unit": "CTN", "grand_total": "50000.00"},
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "exposure_unknown": True,
                    "known_exposure": "0.00",
                    "reason_codes": ["UNIT_AMBIGUITY"],
                },
            },
            {
                "id": "10_alias",
                "name": "Approved supplier SKU alias",
                "po": {"number": "PO-1010", "sku": "FAST-M10-304", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [{"qty": "100", "type": "ACCEPTED"}],
                "alias": {"alias_sku": "VND-HEX-M10-SS", "canonical_sku": "FAST-M10-304"},
                "invoice": {"number": "ALIAS/25-26/010", "sku": "VND-HEX-M10-SS", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "expected": {
                    "status": "MATCHED",
                    "matched_via": "approved_alias",
                    "known_exposure": "0.00",
                },
            },
            {
                "id": "11_no_receipt",
                "name": "Missing GRN receipt",
                "po": {"number": "PO-1011", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "receipts": [],
                "invoice": {"number": "NOGRN/25-26/011", "qty": "100", "rate": "500.00", "unit": "PCS"},
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "reason_codes": ["MISSING_RECEIPT"],
                    "known_exposure": "50000.00",
                },
            },
            {
                "id": "12_rounding",
                "name": "Rounding tolerance 0.01 vs 0.02",
                "policy": {"amount_rounding_tolerance": "0.01"},
                "within_diff": "0.01",
                "flagged_diff": "0.02",
                "expected": {
                    "within_status": "MATCHED",
                    "flagged_status": "NEEDS_REVIEW",
                    "flagged_reason_codes": ["TOTAL_MISMATCH"],
                },
            },
            {
                "id": "13_tax_arithmetic",
                "name": "Tax & grand total arithmetic mismatch",
                "subtotal": "10000.00",
                "stated_tax_total": "1800.00",
                "grand_total": "11900.00",
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "unexplained_total_diff": "100.00",
                    "reason_codes": ["TOTAL_MISMATCH"],
                },
            },
            {
                "id": "14_weak_scan",
                "name": "Weak OCR requires human confirmation",
                "expected": {
                    "status": "NEEDS_REVIEW",
                    "reason_codes_contains": "WEAK_OCR",
                    "auto_cleared": False,
                },
            },
            {
                "id": "15_concurrency",
                "name": "Optimistic concurrency and capacity lock",
                "expected": {
                    "stale_edit_status_code": 409,
                    "no_over_allocation": True,
                },
            },
            {
                "id": "16_isolation",
                "name": "Cross-workspace isolation",
                "expected": {
                    "cross_tenant_status_codes": [403, 404],
                    "zero_content_leakage": True,
                },
            },
        ],
    }
    (FIXTURES_DIR / "expected_results.json").write_text(
        json.dumps(expected, indent=2), encoding="utf-8"
    )
    print(f"Generated fixtures in {FIXTURES_DIR}")


if __name__ == "__main__":
    generate_all()

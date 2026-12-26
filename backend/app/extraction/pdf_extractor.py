"""Layout-aware PDF extraction (pdfplumber + pypdf) and browser OCR payload parser."""

from __future__ import annotations

import io
import re
from decimal import Decimal
from typing import Any

import pdfplumber
import pypdf
from pypdf.errors import PdfReadError, PdfStreamError

from backend.app.extraction.validators import (
    format_decimal_str,
    parse_date_safe,
    parse_decimal_strict,
)

MIN_PDF_TEXT_CHARS = 25
WEAK_OCR_CONFIDENCE_THRESHOLD = 0.78

_GSTIN_RE = re.compile(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")
_INLINE_LABEL_SPLIT_RE = re.compile(
    r"\s+(?=(?:Supplier|Vendor|Seller|Buyer|Date|Invoice\s+Date|PO\s+Date|PO\s+Ref(?:erence)?|"
    r"Document\s+No\.?|Invoice\s+No\.?|Currency|GSTIN|Subtotal|Sub-total|CGST(?:\s+\d+%?)?|"
    r"SGST(?:\s+\d+%?)?|IGST(?:\s+\d+%?)?|Other\s+Charges|Grand\s+Total|Total\s+Tax|"
    r"Tax\s+Total|Discount)\s*:)",
    re.IGNORECASE,
)

_HEADER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "raw_supplier_name",
        re.compile(r"^(?:Supplier|Vendor|Seller|From|Billed\s+By)\s*:\s*(.+)$", re.I),
    ),
    ("raw_gstin", re.compile(r"^GSTIN(?:\s*/\s*UIN)?\s*[:\s]+([A-Z0-9?]{10,18})$", re.I)),
    (
        "po_reference_raw",
        re.compile(
            r"^(?:PO\s+Ref(?:erence)?|Purchase\s+Order(?:\s+No\.?)?|Order\s+Ref(?:erence)?)"
            r"\s*:\s*(.+)$",
            re.I,
        ),
    ),
    (
        "doc_number_raw",
        re.compile(
            r"^(?:Document\s+No\.?|Invoice\s+(?:No\.?|Number|#)|PO\s+(?:No\.?|Number|#)|"
            r"GRN\s+(?:No\.?|Number|#)|Credit\s+Note\s+(?:No\.?|Number|#))\s*:\s*(.+)$",
            re.I,
        ),
    ),
    (
        "doc_date_raw",
        re.compile(
            r"^(?:Invoice\s+Date|PO\s+Date|Document\s+Date|GRN\s+Date|Date)\s*:\s*(.+)$",
            re.I,
        ),
    ),
    ("currency", re.compile(r"^Currency\s*:\s*([A-Z]{3})\b", re.I)),
]

_SUMMARY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "subtotal",
        re.compile(r"^(?:Sub\s*-?\s*total|Taxable\s+(?:Value|Amount))\s*[:\s]+(.+)$", re.I),
    ),
    (
        "discount_amount",
        re.compile(r"^(?:Discount(?:\s+Amount)?|Less\s+Discount)\s*[:\s]+(.+)$", re.I),
    ),
    ("cgst_amount", re.compile(r"^CGST(?:\s*@?\s*\d+(?:\.\d+)?%?)?\s*[:\s]+(.+)$", re.I)),
    ("sgst_amount", re.compile(r"^SGST(?:\s*@?\s*\d+(?:\.\d+)?%?)?\s*[:\s]+(.+)$", re.I)),
    ("igst_amount", re.compile(r"^IGST(?:\s*@?\s*\d+(?:\.\d+)?%?)?\s*[:\s]+(.+)$", re.I)),
    (
        "other_charges",
        re.compile(
            r"^(?:Other\s+Charges|Freight|Shipping|Packing(?:\s+Charges)?)\s*[:\s]+(.+)$",
            re.I,
        ),
    ),
    (
        "stated_tax_total",
        re.compile(
            r"^(?:Total\s+Tax|Tax\s+Total|Stated\s+Tax(?:\s+Total)?|GST\s+Total|Total\s+GST)"
            r"\s*[:\s]+(.+)$",
            re.I,
        ),
    ),
    (
        "grand_total",
        re.compile(
            r"^(?:Grand\s+Total(?:\s*\([A-Z]{3}\))?|Total\s+Amount(?:\s+Payable)?|"
            r"Invoice\s+Total|Amount\s+Payable)\s*[:\s]+(.+)$",
            re.I,
        ),
    ),
]

_STANDALONE_LABEL_RE = re.compile(
    r"^(?:Supplier|Vendor|Seller|Buyer|GSTIN|Document\s+No\.?|Invoice\s+No\.?|PO\s+Ref(?:erence)?|"
    r"Date|Currency|Subtotal|Sub-total|Discount|CGST|SGST|IGST|Other\s+Charges|"
    r"Total\s+Tax|Tax\s+Total|Grand\s+Total(?:\s*\([A-Z]{3}\))?)\s*:?$",
    re.I,
)

_TABLE_COL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "line_number": ("line", "sr", "sr.", "s.no", "sno", "no", "#"),
    "sku_raw": ("sku", "item code", "code", "part", "part no", "material"),
    "description_raw": ("description", "particulars", "item", "item name", "product"),
    "hsn_code": ("hsn", "hsn/sac", "sac"),
    "quantity": ("qty", "quantity", "qnty"),
    "unit_raw": ("unit", "uom"),
    "unit_price": ("rate", "price", "unit price", "unit rate"),
    "tax_amount": ("tax", "gst", "tax amt", "gst amt"),
    "line_total": ("amount", "total", "line total", "net amount", "value"),
}

_HEADERLESS_LINE_RE = re.compile(
    r"^\s*(\d{1,3})\s+([A-Z0-9][A-Z0-9._/-]{1,32})\s+(.+?)\s+"
    r"([\d?]+(?:\.[\d?]+)?)\s+([A-Za-z]{1,10})\s+"
    r"([\d?][\d?,]*(?:\.[\d?]+)?)\s+([\d?][\d?,]*(?:\.[\d?]+)?)\s*$"
)


class PDFExtractionError(ValueError):
    """Raised when a PDF is encrypted, empty, or structurally corrupt."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def _union_bbox(
    words: list[dict[str, Any]], page_num: int | None = None
) -> dict[str, Any] | None:
    if not words:
        return None
    bbox: dict[str, Any] = {
        "x0": round(min(float(w["x0"]) for w in words), 4),
        "y0": round(min(float(w["y0"]) for w in words), 4),
        "x1": round(max(float(w["x1"]) for w in words), 4),
        "y1": round(max(float(w["y1"]) for w in words), 4),
    }
    if page_num is not None:
        bbox["page"] = page_num
    return bbox


def _cluster_words_into_lines(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not words:
        return []
    ordered = sorted(words, key=lambda w: ((w["y0"] + w["y1"]) * 0.5, w["x0"]))
    lines: list[list[dict[str, Any]]] = []
    line_y_centers: list[float] = []
    line_heights: list[float] = []

    for w in ordered:
        wy = (w["y0"] + w["y1"]) * 0.5
        wh = max(0.004, w["y1"] - w["y0"])
        if lines:
            tol = max(0.007, 0.55 * min(wh, line_heights[-1]))
            if abs(wy - line_y_centers[-1]) <= tol:
                lines[-1].append(w)
                n = len(lines[-1])
                line_y_centers[-1] = (line_y_centers[-1] * (n - 1) + wy) / n
                line_heights[-1] = (line_heights[-1] * (n - 1) + wh) / n
                continue
        lines.append([w])
        line_y_centers.append(wy)
        line_heights.append(wh)

    for row in lines:
        row.sort(key=lambda w: w["x0"])
    return lines


def _split_row_into_segments(
    row_words: list[dict[str, Any]],
    gap_threshold: float = 0.030,
) -> list[dict[str, Any]]:
    if not row_words:
        return []
    groups: list[list[dict[str, Any]]] = [[row_words[0]]]
    for w in row_words[1:]:
        prev = groups[-1][-1]
        if (w["x0"] - prev["x1"]) > gap_threshold:
            groups.append([w])
        else:
            groups[-1].append(w)

    # Merge standalone label segments (e.g. "Subtotal") with right-aligned value on same row.
    merged: list[list[dict[str, Any]]] = []
    idx = 0
    while idx < len(groups):
        curr_text = " ".join(w["text"] for w in groups[idx]).strip()
        if _STANDALONE_LABEL_RE.match(curr_text) and idx + 1 < len(groups):
            next_text = " ".join(w["text"] for w in groups[idx + 1]).strip()
            if not _STANDALONE_LABEL_RE.match(next_text):
                merged.append(groups[idx] + groups[idx + 1])
                idx += 2
                continue
        merged.append(groups[idx])
        idx += 1

    segments: list[dict[str, Any]] = []
    for grp in merged:
        text = " ".join(w["text"] for w in grp).strip()
        bbox = _union_bbox(grp)
        if not text or bbox is None:
            continue
        # Handle inline labels from OCR lines where gaps were smaller than threshold
        if len(_INLINE_LABEL_SPLIT_RE.findall(text)) >= 1 and ":" in text:
            parts = _INLINE_LABEL_SPLIT_RE.split(text)
            for part in parts:
                part_clean = part.strip()
                if part_clean:
                    segments.append({"text": part_clean, "words": grp, "bbox": bbox})
        else:
            segments.append({"text": text, "words": grp, "bbox": bbox})
    return segments


def _detect_doc_type(pages: list[dict[str, Any]], declared_doc_type: str) -> tuple[str, bool]:
    full_text = "\n".join(
        " ".join(w["text"] for w in page["words"]) for page in pages
    )
    top_text = "\n".join(
        " ".join(w["text"] for w in page["words"] if w["y0"] <= 0.25) for page in pages[:1]
    ) or full_text[:400]

    is_cancelled = bool(re.search(r"\b(?:CANCELLED|CANCELED|VOID\s+INVOICE)\b", top_text, re.I))
    declared_upper = (declared_doc_type or "AUTO").upper()
    if declared_upper != "AUTO":
        return declared_upper, is_cancelled or declared_upper == "CANCELLED"

    if is_cancelled:
        return "CANCELLED", True
    if re.search(r"\b(?:CREDIT\s+NOTE|CR\.?\s*NOTE)\b", top_text, re.I):
        return "CREDIT_NOTE", False
    if re.search(r"\b(?:RETURN\s+NOTE|GOODS\s+RETURN|MATERIAL\s+RETURN)\b", top_text, re.I):
        return "RETURN", False
    if re.search(r"\b(?:GOODS\s+RECEIPT(?:\s+NOTE)?|GRN)\b", top_text, re.I):
        return "GRN", False
    if re.search(r"\bPURCHASE\s+ORDER\b", top_text, re.I):
        return "PO", False
    if re.search(
        r"\b(?:TAX\s+INVOICE|PROFORMA\s+INVOICE|COMMERCIAL\s+INVOICE|INVOICE)\b",
        top_text,
        re.I,
    ):
        return "INVOICE", False

    # Fallback scan across full text if title wasn't in top 25%
    if re.search(r"\bCREDIT\s+NOTE\b", full_text, re.I):
        return "CREDIT_NOTE", False
    if re.search(r"\bGOODS\s+RECEIPT\b", full_text, re.I):
        return "GRN", False
    if re.search(r"\bPURCHASE\s+ORDER\b", full_text, re.I):
        return "PO", False
    if re.search(r"\bINVOICE\b", full_text, re.I):
        return "INVOICE", False
    return "UNKNOWN", False


def _match_column_role(cell_text: str) -> str | None:
    norm = re.sub(r"[^a-z0-9./ ]", "", cell_text.lower()).strip()
    for role, aliases in _TABLE_COL_KEYWORDS.items():
        if norm in aliases:
            return role
    for role, aliases in _TABLE_COL_KEYWORDS.items():
        if any(norm == a or norm.startswith(a + " ") for a in aliases):
            return role
    return None


def _group_row_into_cells(row_words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not row_words:
        return []
    cells: list[list[dict[str, Any]]] = [[row_words[0]]]
    for w in row_words[1:]:
        prev = cells[-1][-1]
        if (w["x0"] - prev["x1"]) > 0.012:
            cells.append([w])
        else:
            cells[-1].append(w)
    out: list[dict[str, Any]] = []
    for grp in cells:
        out.append(
            {
                "text": " ".join(w["text"] for w in grp).strip(),
                "words": grp,
                "x0": min(w["x0"] for w in grp),
                "x1": max(w["x1"] for w in grp),
                "xc": (min(w["x0"] for w in grp) + max(w["x1"] for w in grp)) * 0.5,
            }
        )
    return out


def _is_summary_or_footer_row(row_text: str) -> bool:
    stripped = row_text.strip()
    if not stripped:
        return False
    for _, pat in _SUMMARY_PATTERNS:
        if pat.match(stripped):
            return True
    if _STANDALONE_LABEL_RE.match(stripped):
        return True
    return bool(
        re.match(r"^(?:Notes|Export\s+Marker|Terms|Authorized\s+Signatory)\s*:", stripped, re.I)
    )


_NUMERIC_COL_ROLES = {"quantity", "unit_price", "tax_amount", "line_total"}


def _assign_word_to_column(
    word: dict[str, Any],
    columns: list[dict[str, Any]],
) -> str:
    """Assign an individual word to a table column using header alignment spans."""
    wx0, wx1 = float(word["x0"]), float(word["x1"])
    is_num_token = bool(re.match(r"^[\d,?.+-]+$", str(word.get("text") or "").strip()))

    overlaps: list[tuple[float, str]] = []
    for col in columns:
        left_pad = 0.032 if (col["role"] in _NUMERIC_COL_ROLES and is_num_token) else 0.004
        c_left = col["x0"] - left_pad
        c_right = col["x1"] + 0.006
        overlap = min(wx1, c_right) - max(wx0, c_left)
        if overlap > 0:
            overlaps.append((overlap, col["role"]))
    if overlaps:
        overlaps.sort(reverse=True)
        return overlaps[0][1]

    # Assign words extending rightward (e.g. long Description) to last column left of wx0.
    chosen = columns[0]["role"]
    for col in columns:
        if (col["x0"] - 0.004) <= wx0:
            chosen = col["role"]
        else:
            break
    return chosen


def _build_line_dict(
    *,
    line_number: int,
    sku_raw: str | None,
    description_raw: str | None,
    hsn_code: str | None,
    qty_raw: str | None,
    unit_raw: str | None,
    rate_raw: str | None,
    tax_raw: str | None,
    total_raw: str | None,
    page_num: int,
    row_words: list[dict[str, Any]],
    has_ocr_conf: bool,
    warnings: list[str],
) -> dict[str, Any]:
    qty_dec = parse_decimal_strict(qty_raw)
    rate_dec = parse_decimal_strict(rate_raw)
    tax_dec = parse_decimal_strict(tax_raw)
    total_dec = parse_decimal_strict(total_raw)

    needs_confirmation = False
    if qty_raw and qty_dec is None:
        needs_confirmation = True
        warnings.append(f"Line {line_number}: illegible quantity '{qty_raw}'.")
    if rate_raw and rate_dec is None:
        needs_confirmation = True
        warnings.append(f"Line {line_number}: illegible unit_price '{rate_raw}'.")
    if total_raw and total_dec is None:
        needs_confirmation = True
        warnings.append(f"Line {line_number}: illegible line_total '{total_raw}'.")

    confs = [float(w["confidence"]) for w in row_words if w.get("confidence") is not None]
    line_conf = round(sum(confs) / len(confs), 4) if confs else (None if has_ocr_conf else 1.0)
    if line_conf is not None and line_conf < WEAK_OCR_CONFIDENCE_THRESHOLD:
        needs_confirmation = True

    bbox = _union_bbox(row_words, page_num=page_num)
    return {
        "line_number": line_number,
        "sku_raw": sku_raw.strip() if sku_raw else None,
        "description_raw": description_raw.strip() if description_raw else None,
        "hsn_code": hsn_code.strip() if hsn_code else None,
        "quantity": format_decimal_str(qty_dec, min_places=0),
        "quantity_raw": qty_raw.strip() if qty_raw else None,
        "unit_raw": unit_raw.strip() if unit_raw else None,
        "unit_price": format_decimal_str(rate_dec, min_places=2),
        "unit_price_raw": rate_raw.strip() if rate_raw else None,
        "discount_amount": None,
        "tax_amount": format_decimal_str(tax_dec, min_places=2),
        "line_total": format_decimal_str(total_dec, min_places=2),
        "source_page": page_num,
        "source_bbox_json": bbox,
        "confidence": line_conf,
        "needs_confirmation": needs_confirmation,
    }


def _extract_lines_from_pages(
    pages: list[dict[str, Any]],
    has_ocr_conf: bool,
    warnings: list[str],
) -> tuple[list[dict[str, Any]], int | None]:
    extracted_lines: list[dict[str, Any]] = []
    first_table_y_key: tuple[int, float] | None = None

    for page in pages:
        pnum = page["page"]
        rows = _cluster_words_into_lines(page["words"])
        active_columns: list[dict[str, Any]] | None = None
        in_summary = False

        for row_words in rows:
            row_text = " ".join(w["text"] for w in row_words).strip()
            if not row_text:
                continue
            if _is_summary_or_footer_row(row_text):
                in_summary = True
                active_columns = None
                continue

            cells = _group_row_into_cells(row_words)
            # Check if this row is a table header row
            matched_cols: list[dict[str, Any]] = []
            seen_roles: set[str] = set()
            for cell in cells:
                role = _match_column_role(cell["text"])
                if role and role not in seen_roles:
                    seen_roles.add(role)
                    matched_cols.append(
                        {
                            "role": role,
                            "x0": cell["x0"],
                            "x1": cell["x1"],
                            "xc": cell["xc"],
                        }
                    )
            if len(matched_cols) >= 3 and (
                "quantity" in seen_roles or "unit_price" in seen_roles or "line_total" in seen_roles
            ):
                matched_cols.sort(key=lambda c: c["x0"])
                active_columns = matched_cols
                in_summary = False
                if first_table_y_key is None:
                    first_table_y_key = (pnum, row_words[0]["y0"])
                continue

            if active_columns and not in_summary:
                buckets: dict[str, list[str]] = {}
                for word in row_words:
                    role = _assign_word_to_column(word, active_columns)
                    buckets.setdefault(role, []).append(word["text"])

                qty_raw = " ".join(buckets.get("quantity", [])).strip() or None
                rate_raw = " ".join(buckets.get("unit_price", [])).strip() or None
                total_raw = " ".join(buckets.get("line_total", [])).strip() or None
                sku_raw = " ".join(buckets.get("sku_raw", [])).strip() or None
                desc_raw = " ".join(buckets.get("description_raw", [])).strip() or None
                unit_raw = " ".join(buckets.get("unit_raw", [])).strip() or None
                hsn_code = " ".join(buckets.get("hsn_code", [])).strip() or None
                tax_raw = " ".join(buckets.get("tax_amount", [])).strip() or None
                ln_raw = " ".join(buckets.get("line_number", [])).strip()

                # Continuation line (wrapped description with no numeric columns)
                if (
                    extracted_lines
                    and not ln_raw
                    and not qty_raw
                    and not rate_raw
                    and not total_raw
                    and (desc_raw or sku_raw)
                ):
                    extra_desc = " ".join(p for p in (sku_raw, desc_raw) if p)
                    prev_line = extracted_lines[-1]
                    prev_line["description_raw"] = (
                        f"{prev_line['description_raw']} {extra_desc}".strip()
                        if prev_line.get("description_raw")
                        else extra_desc
                    )
                    if prev_line.get("source_bbox_json") and row_words:
                        rb = _union_bbox(row_words, page_num=pnum)
                        if rb:
                            pb = prev_line["source_bbox_json"]
                            pb["x0"] = min(pb["x0"], rb["x0"])
                            pb["y0"] = min(pb["y0"], rb["y0"])
                            pb["x1"] = max(pb["x1"], rb["x1"])
                            pb["y1"] = max(pb["y1"], rb["y1"])
                    continue

                if qty_raw or total_raw or sku_raw:
                    line_num = int(ln_raw) if ln_raw.isdigit() else (len(extracted_lines) + 1)
                    extracted_lines.append(
                        _build_line_dict(
                            line_number=line_num,
                            sku_raw=sku_raw,
                            description_raw=desc_raw,
                            hsn_code=hsn_code,
                            qty_raw=qty_raw,
                            unit_raw=unit_raw,
                            rate_raw=rate_raw,
                            tax_raw=tax_raw,
                            total_raw=total_raw,
                            page_num=pnum,
                            row_words=row_words,
                            has_ocr_conf=has_ocr_conf,
                            warnings=warnings,
                        )
                    )
                    continue

            # Headerless scan line fallback (e.g. "1 SEAL-NIT-40 ... 50 PCS 200.00 10000.00")
            m = _HEADERLESS_LINE_RE.match(row_text)
            if m:
                if first_table_y_key is None:
                    first_table_y_key = (pnum, row_words[0]["y0"])
                extracted_lines.append(
                    _build_line_dict(
                        line_number=int(m.group(1)),
                        sku_raw=m.group(2),
                        description_raw=m.group(3),
                        hsn_code=None,
                        qty_raw=m.group(4),
                        unit_raw=m.group(5),
                        rate_raw=m.group(6),
                        tax_raw=None,
                        total_raw=m.group(7),
                        page_num=pnum,
                        row_words=row_words,
                        has_ocr_conf=has_ocr_conf,
                        warnings=warnings,
                    )
                )

    return extracted_lines, (first_table_y_key[0] if first_table_y_key else None)


def _clean_doc_number(raw: str) -> tuple[str, bool]:
    """Clean trailing parenthetical OCR annotation while preserving leading zeros."""
    note_match = re.match(
        r"^(.+?)(?:\s{2,}|\s+(?=\([^)]*(?:faded|blur|illegible|unclear|scan|ocr|copy)))"
        r"\(([^)]+)\)\s*$",
        raw.strip(),
        re.IGNORECASE,
    )
    if note_match:
        return note_match.group(1).strip(), True
    return raw.strip(), False


def _detect_currency(full_text: str, explicit_currency: str | None) -> str:
    if explicit_currency:
        return explicit_currency.upper()
    if "₹" in full_text or re.search(r"\bINR\b", full_text, re.I):
        return "INR"
    if re.search(r"\bUSD\b", full_text, re.I) or "$" in full_text:
        return "USD"
    if re.search(r"\bEUR\b", full_text, re.I) or "€" in full_text:
        return "EUR"
    if re.search(r"\bGBP\b", full_text, re.I) or "£" in full_text:
        return "GBP"
    return "INR"


def _parse_pages_to_extraction(
    pages: list[dict[str, Any]],
    *,
    declared_doc_type: str,
    extraction_method: str,
    has_ocr_conf: bool,
    page_confidences: list[float],
) -> dict[str, Any]:
    warnings: list[str] = []
    weak_ocr_reasons: list[str] = []
    all_words = [w for p in pages for w in p["words"]]
    extracted_char_count = sum(len(w["text"].strip()) for w in all_words)

    if extraction_method == "pdf_layout" and extracted_char_count < MIN_PDF_TEXT_CHARS:
        detected = declared_doc_type.upper() if declared_doc_type.upper() != "AUTO" else "UNKNOWN"
        return {
            "doc_type": detected,
            "is_cancelled": detected == "CANCELLED",
            "needs_ocr": True,
            "weak_ocr": False,
            "weak_ocr_reasons": [],
            "extraction_method": extraction_method,
            "page_count": len(pages),
            "extracted_char_count": extracted_char_count,
            "overall_confidence": 0.0,
            "raw_supplier_name": None,
            "raw_gstin": None,
            "doc_number_raw": None,
            "doc_date_raw": None,
            "doc_date_iso": None,
            "date_ambiguous": False,
            "po_reference_raw": None,
            "currency": "INR",
            "subtotal": None,
            "discount_amount": None,
            "cgst_amount": None,
            "sgst_amount": None,
            "igst_amount": None,
            "other_charges": None,
            "stated_tax_total": None,
            "grand_total": None,
            "source_page": 1 if pages else None,
            "source_bbox_json": None,
            "field_bboxes": {},
            "pages": pages,
            "lines": [],
            "warnings": ["Extracted text below threshold (< 25 chars); browser OCR required."],
        }

    doc_type, is_cancelled = _detect_doc_type(pages, declared_doc_type)
    lines, _ = _extract_lines_from_pages(pages, has_ocr_conf=has_ocr_conf, warnings=warnings)

    header_vals: dict[str, Any] = {
        "raw_supplier_name": None,
        "raw_gstin": None,
        "doc_number_raw": None,
        "doc_date_raw": None,
        "doc_date_iso": None,
        "date_ambiguous": False,
        "po_reference_raw": None,
        "currency": None,
    }
    summary_vals: dict[str, str | None] = {
        "subtotal": None,
        "discount_amount": None,
        "cgst_amount": None,
        "sgst_amount": None,
        "igst_amount": None,
        "other_charges": None,
        "stated_tax_total": None,
        "grand_total": None,
    }
    field_bboxes: dict[str, dict[str, Any]] = {}
    header_words_for_bbox: list[dict[str, Any]] = []

    for page in pages:
        pnum = page["page"]
        rows = _cluster_words_into_lines(page["words"])
        for row_words in rows:
            segments = _split_row_into_segments(row_words)
            for seg in segments:
                seg_text = seg["text"]
                seg_bbox = {**seg["bbox"], "page": pnum}

                for key, pat in _HEADER_PATTERNS:
                    if header_vals.get(key):
                        continue
                    m = pat.match(seg_text)
                    if not m:
                        continue
                    val = m.group(1).strip()
                    if key == "doc_number_raw":
                        val, had_note = _clean_doc_number(val)
                        if had_note:
                            weak_ocr_reasons.append(f"Annotated/faded doc_number: '{seg_text}'")
                    elif key == "doc_date_raw":
                        iso, ambig = parse_date_safe(val)
                        header_vals["doc_date_iso"] = iso
                        header_vals["date_ambiguous"] = ambig
                        if ambig:
                            warnings.append(f"Ambiguous document date format: '{val}'.")
                    header_vals[key] = val
                    field_bboxes[key] = seg_bbox
                    if pnum == 1:
                        header_words_for_bbox.extend(seg["words"])

                for key, pat in _SUMMARY_PATTERNS:
                    if summary_vals.get(key) is not None:
                        continue
                    m = pat.match(seg_text)
                    if not m:
                        continue
                    last_idx = m.lastindex
                    if last_idx is None:
                        continue
                    raw_val = m.group(last_idx).strip()
                    if key == "grand_total" and last_idx >= 2 and m.group(1):
                        header_vals["currency"] = header_vals["currency"] or m.group(1).upper()
                    parsed_dec = parse_decimal_strict(raw_val)
                    if parsed_dec is None:
                        weak_ocr_reasons.append(f"Illegible numeric value for {key}: '{raw_val}'")
                        warnings.append(f"Could not parse {key} cleanly: '{raw_val}'.")
                    else:
                        summary_vals[key] = format_decimal_str(parsed_dec, min_places=2)
                        field_bboxes[key] = seg_bbox

    full_text = "\n".join(" ".join(w["text"] for w in p["words"]) for p in pages)
    if not header_vals["raw_gstin"]:
        gst_m = _GSTIN_RE.search(full_text)
        if gst_m:
            header_vals["raw_gstin"] = gst_m.group(1)

    if doc_type == "PO" and not header_vals["po_reference_raw"] and header_vals["doc_number_raw"]:
        header_vals["po_reference_raw"] = header_vals["doc_number_raw"]

    # Sum CGST + SGST + IGST when components exist and tax total wasn't printed separately
    if summary_vals["stated_tax_total"] is None:
        tax_parts = [
            parse_decimal_strict(summary_vals[k])
            for k in ("cgst_amount", "sgst_amount", "igst_amount")
        ]
        present_parts = [p for p in tax_parts if p is not None]
        if present_parts:
            tax_sum = sum(present_parts, Decimal(0))
            summary_vals["stated_tax_total"] = format_decimal_str(tax_sum, min_places=2)

    currency = _detect_currency(full_text, header_vals["currency"])

    # Compute confidence & weak_ocr flags
    word_confs = [float(w["confidence"]) for w in all_words if w.get("confidence") is not None]
    all_confs = word_confs if word_confs else page_confidences
    overall_confidence: float | None
    if all_confs:
        overall_confidence = round(sum(all_confs) / len(all_confs), 4)
    elif extraction_method == "pdf_layout":
        overall_confidence = 1.0
    else:
        overall_confidence = None

    weak_ocr = False
    if extraction_method == "browser_ocr":
        if overall_confidence is not None and overall_confidence < WEAK_OCR_CONFIDENCE_THRESHOLD:
            weak_ocr = True
            weak_ocr_reasons.append(
                f"Average OCR confidence {overall_confidence:.2f} below "
                f"{WEAK_OCR_CONFIDENCE_THRESHOLD:.2f}."
            )
        if "?" in full_text or "\ufffd" in full_text:
            weak_ocr = True
            weak_ocr_reasons.append(
                "Ambiguous OCR placeholder glyph ('?' or replacement char) detected."
            )
        if any(line["needs_confirmation"] for line in lines):
            weak_ocr = True
            weak_ocr_reasons.append(
                "One or more line items contain low-confidence or illegible numbers."
            )
        if weak_ocr_reasons:
            weak_ocr = True

    header_bbox = _union_bbox(header_words_for_bbox, page_num=1) if header_words_for_bbox else None

    return {
        "doc_type": doc_type,
        "is_cancelled": is_cancelled,
        "needs_ocr": False,
        "weak_ocr": weak_ocr,
        "weak_ocr_reasons": weak_ocr_reasons,
        "extraction_method": extraction_method,
        "page_count": len(pages),
        "extracted_char_count": extracted_char_count,
        "overall_confidence": overall_confidence,
        "raw_supplier_name": header_vals["raw_supplier_name"],
        "raw_gstin": header_vals["raw_gstin"],
        "doc_number_raw": header_vals["doc_number_raw"],
        "doc_date_raw": header_vals["doc_date_raw"],
        "doc_date_iso": header_vals["doc_date_iso"],
        "date_ambiguous": header_vals["date_ambiguous"],
        "po_reference_raw": header_vals["po_reference_raw"],
        "currency": currency,
        "subtotal": summary_vals["subtotal"],
        "discount_amount": summary_vals["discount_amount"],
        "cgst_amount": summary_vals["cgst_amount"],
        "sgst_amount": summary_vals["sgst_amount"],
        "igst_amount": summary_vals["igst_amount"],
        "other_charges": summary_vals["other_charges"],
        "stated_tax_total": summary_vals["stated_tax_total"],
        "grand_total": summary_vals["grand_total"],
        "source_page": 1 if pages else None,
        "source_bbox_json": header_bbox,
        "field_bboxes": field_bboxes,
        "pages": pages,
        "lines": lines,
        "warnings": warnings,
    }


def extract_pdf_layout(content: bytes, declared_doc_type: str = "AUTO") -> dict[str, Any]:
    """Extract layout-normalized words, header fields, tax totals, and lines from PDF bytes."""
    if not content or not content.startswith(b"%PDF-"):
        raise PDFExtractionError(
            "MAGIC_BYTE_MISMATCH",
            "Input bytes do not represent a valid PDF file.",
        )

    try:
        reader = pypdf.PdfReader(io.BytesIO(content), strict=False)
    except (PdfReadError, PdfStreamError, ValueError, KeyError, IndexError) as exc:
        if b"/Encrypt" in content:
            raise PDFExtractionError(
                "PDF_ENCRYPTED", "Encrypted PDFs cannot be extracted."
            ) from exc
        if len(content.strip()) < 64 or b"/Page" not in content:
            raise PDFExtractionError("PDF_EMPTY", "Empty PDF without document pages.") from exc
        raise PDFExtractionError("PDF_CORRUPT", f"Corrupt PDF structure: {exc}") from exc

    if reader.is_encrypted:
        raise PDFExtractionError("PDF_ENCRYPTED", "Encrypted PDFs cannot be extracted.")
    if len(reader.pages) == 0:
        raise PDFExtractionError("PDF_EMPTY", "PDF contains 0 pages.")

    pages: list[dict[str, Any]] = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            width = float(page.width or 1.0)
            height = float(page.height or 1.0)
            raw_words = (
                page.extract_words(x_tolerance=3, y_tolerance=3, keep_blank_chars=False) or []
            )
            norm_words: list[dict[str, Any]] = []
            for w in raw_words:
                txt = str(w.get("text") or "").strip()
                if not txt:
                    continue
                norm_words.append(
                    {
                        "text": txt,
                        "x0": round(max(0.0, min(1.0, float(w["x0"]) / width)), 4),
                        "y0": round(max(0.0, min(1.0, float(w["top"]) / height)), 4),
                        "x1": round(max(0.0, min(1.0, float(w["x1"]) / width)), 4),
                        "y1": round(max(0.0, min(1.0, float(w["bottom"]) / height)), 4),
                    }
                )
            pages.append(
                {
                    "page": idx,
                    "width": round(width, 2),
                    "height": round(height, 2),
                    "char_count": sum(len(w["text"]) for w in norm_words),
                    "words": norm_words,
                }
            )

    return _parse_pages_to_extraction(
        pages,
        declared_doc_type=declared_doc_type,
        extraction_method="pdf_layout",
        has_ocr_conf=False,
        page_confidences=[],
    )


def _normalize_conf(raw_conf: Any) -> float | None:
    if raw_conf is None:
        return None
    val = float(raw_conf)
    if val > 1.0:
        val /= 100.0
    return round(max(0.0, min(1.0, val)), 4)


def _normalize_ocr_word(
    raw_word: dict[str, Any],
    width: float,
    height: float,
) -> dict[str, Any] | None:
    txt = str(raw_word.get("text") or "").strip()
    if not txt:
        return None
    bbox = raw_word.get("bbox")
    if isinstance(bbox, dict):
        x0 = bbox.get("x0", 0.0)
        y0 = bbox.get("y0", 0.0)
        x1 = bbox.get("x1", 0.0)
        y1 = bbox.get("y1", 0.0)
    elif isinstance(bbox, list | tuple) and len(bbox) >= 4:
        x0, y0, x1, y1 = bbox[0], bbox[1], bbox[2], bbox[3]
    else:
        x0 = raw_word.get("x0", 0.0)
        y0 = raw_word.get("y0", 0.0)
        x1 = raw_word.get("x1", 0.0)
        y1 = raw_word.get("y1", 0.0)

    fx0, fy0, fx1, fy1 = float(x0), float(y0), float(x1), float(y1)
    if max(fx0, fx1) > 1.0 and width > 1.0:
        fx0, fx1 = fx0 / width, fx1 / width
    if max(fy0, fy1) > 1.0 and height > 1.0:
        fy0, fy1 = fy0 / height, fy1 / height

    conf = _normalize_conf(raw_word.get("confidence", raw_word.get("conf")))
    out: dict[str, Any] = {
        "text": txt,
        "x0": round(max(0.0, min(1.0, fx0)), 4),
        "y0": round(max(0.0, min(1.0, fy0)), 4),
        "x1": round(max(0.0, min(1.0, fx1)), 4),
        "y1": round(max(0.0, min(1.0, fy1)), 4),
    }
    if conf is not None:
        out["confidence"] = conf
    return out


def _synthesize_words_from_text(text: str, page_conf: float | None) -> list[dict[str, Any]]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    total = max(1, len(lines))
    words: list[dict[str, Any]] = []
    for li, line in enumerate(lines):
        y0 = round((li + 0.5) / (total + 1), 4)
        y1 = round(min(1.0, y0 + 0.025), 4)
        line_len = max(90, len(line))
        for m in re.finditer(r"\S+", line):
            x0 = round(max(0.0, min(0.98, m.start() / line_len)), 4)
            x1 = round(max(x0 + 0.006, min(1.0, m.end() / line_len)), 4)
            w: dict[str, Any] = {"text": m.group(0), "x0": x0, "y0": y0, "x1": x1, "y1": y1}
            if page_conf is not None:
                w["confidence"] = page_conf
            words.append(w)
    return words


def parse_ocr_payload(
    ocr_pages: list[dict[str, Any]],
    declared_doc_type: str = "AUTO",
) -> dict[str, Any]:
    """Parse browser pdfjs-dist + tesseract.js OCR output into the canonical extraction schema."""
    pages: list[dict[str, Any]] = []
    page_confidences: list[float] = []
    has_ocr_conf = False

    for idx, raw_page in enumerate(ocr_pages, start=1):
        pnum = int(raw_page.get("page") or raw_page.get("page_number") or idx)
        width = float(raw_page.get("width") or 1.0)
        height = float(raw_page.get("height") or 1.0)
        page_conf = _normalize_conf(raw_page.get("confidence", raw_page.get("conf")))
        if page_conf is not None:
            page_confidences.append(page_conf)
            has_ocr_conf = True

        norm_words: list[dict[str, Any]] = []
        for raw_w in raw_page.get("words") or []:
            nw = _normalize_ocr_word(raw_w, width=width, height=height)
            if nw is not None:
                if "confidence" in nw:
                    has_ocr_conf = True
                elif page_conf is not None:
                    nw["confidence"] = page_conf
                norm_words.append(nw)

        if not norm_words and raw_page.get("text"):
            norm_words = _synthesize_words_from_text(str(raw_page["text"]), page_conf=page_conf)

        pages.append(
            {
                "page": pnum,
                "width": round(width, 2),
                "height": round(height, 2),
                "char_count": sum(len(w["text"]) for w in norm_words),
                "words": norm_words,
            }
        )

    return _parse_pages_to_extraction(
        pages,
        declared_doc_type=declared_doc_type,
        extraction_method="browser_ocr",
        has_ocr_conf=has_ocr_conf,
        page_confidences=page_confidences,
    )

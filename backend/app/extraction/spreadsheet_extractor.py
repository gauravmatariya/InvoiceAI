"""Safe read-only CSV and XLSX inspection and mapped document extraction."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl

from backend.app.extraction.validators import (
    decode_csv_bytes,
    format_decimal_str,
    is_formula_like,
    parse_date_safe,
    parse_decimal_strict,
)

MAX_INSPECT_SCAN_ROWS = 200
PREVIEW_ROW_LIMIT = 10

CANONICAL_FIELDS: set[str] = {
    "doc_number",
    "po_reference",
    "supplier_name",
    "gstin",
    "doc_date",
    "currency",
    "sku",
    "description",
    "hsn_code",
    "quantity",
    "unit",
    "unit_price",
    "discount_amount",
    "tax_amount",
    "line_total",
    "subtotal",
    "cgst_amount",
    "sgst_amount",
    "igst_amount",
    "other_charges",
    "stated_tax_total",
    "grand_total",
    "event_type",
}

_HEADER_SYNONYMS: dict[str, tuple[str, ...]] = {
    "supplier_name": ("supplier_name", "supplier", "vendor_name", "vendor", "party_name", "seller"),
    "gstin": ("gstin", "supplier_gstin", "vendor_gstin", "gst_no", "gst_number"),
    "currency": ("currency", "curr", "ccy"),
    "sku": ("sku", "item_code", "part_no", "part_number", "material_code", "product_code"),
    "description": ("description", "item_description", "particulars", "item_name", "product_name"),
    "hsn_code": ("hsn", "hsn_code", "sac", "hsn_sac"),
    "quantity": ("quantity", "qty", "ordered_qty", "billed_qty", "received_qty", "accepted_qty"),
    "unit": ("unit", "uom", "unit_of_measure"),
    "unit_price": ("unit_price", "expected_rate", "rate", "price", "unit_rate"),
    "discount_amount": ("discount", "discount_amount", "disc_amt"),
    "tax_amount": ("tax_amount", "tax", "gst_amount", "gst_amt"),
    "line_total": ("line_total", "amount", "line_amount", "net_amount", "value"),
    "subtotal": ("subtotal", "sub_total", "taxable_value", "taxable_amount"),
    "cgst_amount": ("cgst", "cgst_amount", "cgst_amt"),
    "sgst_amount": ("sgst", "sgst_amount", "sgst_amt"),
    "igst_amount": ("igst", "igst_amount", "igst_amt"),
    "other_charges": ("other_charges", "freight", "shipping_charges"),
    "stated_tax_total": ("stated_tax_total", "total_tax", "tax_total"),
    "grand_total": ("grand_total", "total_amount", "invoice_total", "net_total"),
    "event_type": ("event_type", "receipt_status", "grn_status", "status", "action"),
}

_NUMERIC_CANONICAL_FIELDS: set[str] = {
    "quantity",
    "unit_price",
    "discount_amount",
    "tax_amount",
    "line_total",
    "subtotal",
    "cgst_amount",
    "sgst_amount",
    "igst_amount",
    "other_charges",
    "stated_tax_total",
    "grand_total",
}

_INTEGER_OR_ID_FORMAT_RE = re.compile(r"^0+$")


def _norm_header(val: str | None) -> str:
    if not val:
        return ""
    return re.sub(r"[^a-z0-9]+", "_", val.strip().lower()).strip("_")


def _format_xlsx_cell(value: Any, number_format: str | None = None) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, int):
        fmt = (number_format or "").strip()
        if fmt and _INTEGER_OR_ID_FORMAT_RE.match(fmt):
            return str(value).zfill(len(fmt))
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        dec = Decimal(str(value))
        txt = format(dec, "f")
        if "." in txt:
            txt = txt.rstrip("0").rstrip(".")
        return txt
    return str(value)


def _read_xlsx_sheets(
    content: bytes,
    max_rows_per_sheet: int | None = None,
) -> tuple[list[str], dict[str, list[list[str | None]]], dict[tuple[str, int, int], str]]:
    """Read XLSX safely with read_only=True, data_only=True and inspect formulas."""
    wb_val = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    wb_frm = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=False)
    sheet_names = list(wb_val.sheetnames)
    sheets_rows: dict[str, list[list[str | None]]] = {}
    formula_cells: dict[tuple[str, int, int], str] = {}

    try:
        for sname in sheet_names:
            ws_val = wb_val[sname]
            ws_frm = wb_frm[sname]
            rows_out: list[list[str | None]] = []

            for r_idx, (val_row, frm_row) in enumerate(
                zip(
                    ws_val.iter_rows(values_only=False),
                    ws_frm.iter_rows(values_only=False),
                    strict=False,
                ),
                start=1,
            ):
                if max_rows_per_sheet is not None and r_idx > max_rows_per_sheet:
                    break
                row_vals: list[str | None] = []
                max_len = max(len(val_row), len(frm_row))
                for c_idx in range(max_len):
                    v_cell = val_row[c_idx] if c_idx < len(val_row) else None
                    f_cell = frm_row[c_idx] if c_idx < len(frm_row) else None

                    raw_formula: str | None = None
                    if f_cell is not None:
                        f_val = f_cell.value
                        if f_cell.data_type == "f" or (
                            isinstance(f_val, str) and is_formula_like(f_val)
                        ):
                            raw_formula = str(f_val or "")
                            formula_cells[(sname, r_idx, c_idx + 1)] = raw_formula

                    if v_cell is None:
                        row_vals.append(None)
                    elif raw_formula is not None and v_cell.value is None:
                        row_vals.append(None)
                    else:
                        num_fmt = getattr(v_cell, "number_format", None)
                        formatted = _format_xlsx_cell(v_cell.value, num_fmt)
                        if formatted is not None and is_formula_like(formatted):
                            formula_cells[(sname, r_idx, c_idx + 1)] = formatted
                            row_vals.append(None)
                        else:
                            row_vals.append(formatted)

                # Trim trailing None cells for clean preview
                while row_vals and row_vals[-1] is None:
                    row_vals.pop()
                rows_out.append(row_vals)
            sheets_rows[sname] = rows_out
    finally:
        wb_val.close()
        wb_frm.close()

    return sheet_names, sheets_rows, formula_cells


def _read_csv_rows(
    content: bytes,
) -> tuple[list[list[str | None]], dict[tuple[str, int, int], str]]:
    text, _ = decode_csv_bytes(content)
    reader = csv.reader(io.StringIO(text))
    rows_out: list[list[str | None]] = []
    formula_cells: dict[tuple[str, int, int], str] = {}
    for r_idx, row in enumerate(reader, start=1):
        row_vals: list[str | None] = []
        for c_idx, cell in enumerate(row, start=1):
            val = cell.strip() if cell is not None else ""
            if not val:
                row_vals.append(None)
            elif is_formula_like(val):
                formula_cells[("CSV", r_idx, c_idx)] = val
                row_vals.append(val)
            else:
                row_vals.append(val)
        rows_out.append(row_vals)
    return rows_out, formula_cells


def _detect_header_row(rows: list[list[str | None]]) -> int:
    known_tokens: set[str] = {
        "po_number",
        "po_no",
        "grn_number",
        "grn_no",
        "invoice_number",
        "inv_no",
        "doc_number",
        "date",
        "po_date",
        "event_date",
        "invoice_date",
    }
    for aliases in _HEADER_SYNONYMS.values():
        known_tokens.update(aliases)

    best_row = 1
    best_score = -1
    for r_idx, row in enumerate(rows[:15], start=1):
        non_empty = [c for c in row if c is not None and str(c).strip() != ""]
        if len(non_empty) < 2:
            continue
        score = 0
        for cell in non_empty:
            norm = _norm_header(cell)
            if norm in known_tokens:
                score += 4
            elif parse_decimal_strict(cell) is None:
                score += 1
        if score > best_score:
            best_score = score
            best_row = r_idx
    return best_row


def _infer_doc_type(sheet_name: str, headers: list[str]) -> str:
    norm_headers = {_norm_header(h) for h in headers if h}
    sname_l = sheet_name.lower()

    if (
        any(h in norm_headers for h in ("grn_number", "grn_no", "event_type", "event_date"))
        or "grn" in sname_l
        or "receipt" in sname_l
    ):
        return "GRN"
    if (
        any(h in norm_headers for h in ("invoice_number", "inv_no", "invoice_no", "invoice_date"))
        or "invoice" in sname_l
    ):
        return "INVOICE"
    if (
        any(h in norm_headers for h in ("po_number", "po_no", "expected_rate", "po_date"))
        or "purchase" in sname_l
        or sname_l.startswith("po")
    ):
        return "PO"
    return "UNKNOWN"


def _auto_detect_column_map(headers: list[str], doc_type: str) -> dict[str, str]:
    column_map: dict[str, str] = {}
    norm_to_raw: dict[str, str] = {}
    for h in headers:
        nh = _norm_header(h)
        if nh and nh not in norm_to_raw:
            norm_to_raw[nh] = h

    doc_type_u = doc_type.upper()
    doc_num_candidates: tuple[str, ...]
    po_ref_candidates: tuple[str, ...]
    date_candidates: tuple[str, ...]
    if doc_type_u == "GRN":
        doc_num_candidates = ("grn_number", "grn_no", "receipt_no", "doc_number", "document_no")
        po_ref_candidates = ("po_number", "po_no", "po_reference", "po_ref", "order_no")
        date_candidates = ("event_date", "grn_date", "receipt_date", "doc_date", "date")
    elif doc_type_u == "PO":
        doc_num_candidates = ("po_number", "po_no", "doc_number", "document_no")
        po_ref_candidates = ("po_reference", "po_ref")
        date_candidates = ("po_date", "order_date", "doc_date", "date")
    else:
        doc_num_candidates = (
            "invoice_number",
            "invoice_no",
            "inv_no",
            "doc_number",
            "document_no",
            "credit_note_no",
        )
        po_ref_candidates = ("po_number", "po_no", "po_reference", "po_ref", "order_no")
        date_candidates = ("invoice_date", "inv_date", "doc_date", "date")

    for cand in doc_num_candidates:
        if cand in norm_to_raw:
            column_map["doc_number"] = norm_to_raw[cand]
            break
    for cand in po_ref_candidates:
        if cand in norm_to_raw:
            column_map["po_reference"] = norm_to_raw[cand]
            break
    for cand in date_candidates:
        if cand in norm_to_raw:
            column_map["doc_date"] = norm_to_raw[cand]
            break

    for canonical, aliases in _HEADER_SYNONYMS.items():
        if canonical in column_map:
            continue
        for alias in aliases:
            if alias in norm_to_raw:
                column_map[canonical] = norm_to_raw[alias]
                break

    return column_map


def _scan_sheet_warnings(
    *,
    sheet_name: str,
    rows: list[list[str | None]],
    header_row: int,
    headers: list[str],
    column_map: dict[str, str],
    formula_cells: dict[tuple[str, int, int], str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    formula_warnings: list[dict[str, Any]] = []
    date_warnings: list[dict[str, Any]] = []
    decimal_warnings: list[dict[str, Any]] = []

    header_lookup = {_norm_header(h): idx for idx, h in enumerate(headers)}
    reverse_map: dict[int, str] = {}
    for canonical, src_header in column_map.items():
        idx = header_lookup.get(_norm_header(src_header))
        if idx is not None:
            reverse_map[idx] = canonical

    for (sname, r_idx, c_idx), formula_str in sorted(formula_cells.items()):
        if sname != sheet_name:
            continue
        col_name = headers[c_idx - 1] if (c_idx - 1) < len(headers) else f"Col {c_idx}"
        formula_warnings.append(
            {
                "code": "FORMULA_CELL_DETECTED",
                "sheet": sheet_name,
                "row": r_idx,
                "column": c_idx,
                "header": col_name,
                "formula": formula_str,
                "message": (
                    f"Formula-like cell detected in {sheet_name} row {r_idx} "
                    f"({col_name}): {formula_str}"
                ),
            }
        )

    for r_idx in range(header_row + 1, min(len(rows), header_row + MAX_INSPECT_SCAN_ROWS) + 1):
        row = rows[r_idx - 1]
        for c_idx, canonical in reverse_map.items():
            if c_idx >= len(row):
                continue
            val = row[c_idx]
            if val is None or str(val).strip() == "":
                continue
            if (sheet_name, r_idx, c_idx + 1) in formula_cells:
                continue
            if canonical == "doc_date":
                iso, ambig = parse_date_safe(val)
                if ambig or iso is None:
                    date_warnings.append(
                        {
                            "code": "AMBIGUOUS_DATE" if ambig else "INVALID_DATE",
                            "sheet": sheet_name,
                            "row": r_idx,
                            "header": headers[c_idx] if c_idx < len(headers) else canonical,
                            "value": val,
                            "message": (
                                f"{'Ambiguous' if ambig else 'Invalid'} date '{val}' "
                                f"at {sheet_name} row {r_idx}."
                            ),
                        }
                    )
            elif canonical in _NUMERIC_CANONICAL_FIELDS:
                if parse_decimal_strict(val) is None:
                    decimal_warnings.append(
                        {
                            "code": "INVALID_DECIMAL",
                            "sheet": sheet_name,
                            "row": r_idx,
                            "header": headers[c_idx] if c_idx < len(headers) else canonical,
                            "value": val,
                            "message": (
                                f"Invalid numeric value '{val}' for {canonical} "
                                f"at {sheet_name} row {r_idx}."
                            ),
                        }
                    )

    return formula_warnings, date_warnings, decimal_warnings


def inspect_spreadsheet(filename: str, content: bytes) -> dict[str, Any]:
    """Inspect CSV or XLSX safely (read-only, never evaluating formulas) and propose mapping."""
    ext = Path(filename or "").suffix.lower()
    if ext == ".csv":
        rows, formula_cells = _read_csv_rows(content)
        sheet_names = ["CSV"]
        sheets_rows = {"CSV": rows}
        file_type = "csv"
    elif ext == ".xlsx":
        sheet_names, sheets_rows, formula_cells = _read_xlsx_sheets(
            content, max_rows_per_sheet=MAX_INSPECT_SCAN_ROWS + 20
        )
        file_type = "xlsx"
    else:
        raise ValueError(f"Unsupported spreadsheet extension '{ext}'. Expected .xlsx or .csv.")

    sheets_meta: dict[str, Any] = {}
    all_formula_warnings: list[dict[str, Any]] = []
    all_date_warnings: list[dict[str, Any]] = []
    all_decimal_warnings: list[dict[str, Any]] = []

    for sname in sheet_names:
        rows = sheets_rows[sname]
        header_row = _detect_header_row(rows)
        raw_headers = rows[header_row - 1] if header_row - 1 < len(rows) else []
        headers = [str(h) if h is not None else "" for h in raw_headers]
        doc_type = _infer_doc_type(sname, headers)
        col_map = _auto_detect_column_map(headers, doc_type)
        preview = [list(r) for r in rows[:PREVIEW_ROW_LIMIT]]
        fw, dw, decw = _scan_sheet_warnings(
            sheet_name=sname,
            rows=rows,
            header_row=header_row,
            headers=headers,
            column_map=col_map,
            formula_cells=formula_cells,
        )
        all_formula_warnings.extend(fw)
        all_date_warnings.extend(dw)
        all_decimal_warnings.extend(decw)
        sheets_meta[sname] = {
            "suggested_header_row": header_row,
            "headers": headers,
            "preview_rows": preview,
            "column_map": col_map,
            "suggested_doc_type": doc_type,
            "total_rows": len(rows),
        }

    primary_sheet = sheet_names[0] if sheet_names else "CSV"
    primary_meta = sheets_meta[primary_sheet]

    return {
        "file_type": file_type,
        "sheet_names": sheet_names,
        "selected_sheet": primary_sheet,
        "suggested_header_row": primary_meta["suggested_header_row"],
        "headers": primary_meta["headers"],
        "preview_rows": primary_meta["preview_rows"],
        "column_map": primary_meta["column_map"],
        "suggested_doc_type": primary_meta["suggested_doc_type"],
        "formula_warnings": all_formula_warnings,
        "date_warnings": all_date_warnings,
        "decimal_warnings": all_decimal_warnings,
        "sheets": sheets_meta,
    }


def _normalize_column_map(column_map: dict[str, str], headers: list[str]) -> dict[str, str]:
    """Accept canonical->header or header->canonical maps and resolve against actual headers."""
    if not column_map:
        return {}
    header_by_norm = {_norm_header(h): h for h in headers if h}

    keys_canonical = sum(1 for k in column_map if _norm_header(k) in CANONICAL_FIELDS)
    vals_canonical = sum(1 for v in column_map.values() if _norm_header(v) in CANONICAL_FIELDS)

    pairs: list[tuple[str, str]]
    if vals_canonical > keys_canonical:
        pairs = [(_norm_header(v), k) for k, v in column_map.items()]
    else:
        pairs = [(_norm_header(k), v) for k, v in column_map.items()]

    resolved: dict[str, str] = {}
    for canonical, src_col in pairs:
        if canonical not in CANONICAL_FIELDS:
            continue
        nh = _norm_header(src_col)
        if nh in header_by_norm:
            resolved[canonical] = header_by_norm[nh]
        elif src_col in headers:
            resolved[canonical] = src_col
    return resolved


def _row_safe_text(
    row: list[str | None],
    field_col_idx: dict[str, int],
    formula_cells: dict[tuple[str, int, int], str],
    effective_sheet: str,
    source_row: int,
    field: str,
) -> str | None:
    idx = field_col_idx.get(field)
    if idx is None or idx >= len(row):
        return None
    if (effective_sheet, source_row, idx + 1) in formula_cells:
        return None
    val = row[idx]
    if val is None:
        return None
    txt = str(val).strip()
    if not txt or is_formula_like(txt):
        return None
    return txt


def _row_decimal(
    row: list[str | None],
    field_col_idx: dict[str, int],
    formula_cells: dict[tuple[str, int, int], str],
    effective_sheet: str,
    source_row: int,
    field: str,
    *,
    min_places: int = 2,
    required: bool = False,
) -> tuple[str | None, str | None, dict[str, Any] | None]:
    idx = field_col_idx.get(field)
    if idx is None or idx >= len(row):
        return None, None, None
    raw_val = row[idx]
    raw_str = str(raw_val).strip() if raw_val is not None else ""
    if (effective_sheet, source_row, idx + 1) in formula_cells or (
        raw_str and is_formula_like(raw_str)
    ):
        return None, raw_str or None, None
    if not raw_str:
        if required:
            dw = {
                "code": "MISSING_REQUIRED_AMOUNT",
                "sheet": effective_sheet,
                "row": source_row,
                "field": field,
                "value": None,
                "message": (
                    f"Missing required numeric field '{field}' at "
                    f"{effective_sheet} row {source_row}."
                ),
            }
            return None, None, dw
        return None, None, None
    dec = parse_decimal_strict(raw_str)
    if dec is None:
        dw = {
            "code": "INVALID_DECIMAL",
            "sheet": effective_sheet,
            "row": source_row,
            "field": field,
            "value": raw_str,
            "message": (
                f"Invalid decimal '{raw_str}' for '{field}' at "
                f"{effective_sheet} row {source_row}."
            ),
        }
        return None, raw_str, dw
    return format_decimal_str(dec, min_places=min_places), raw_str, None


def parse_mapped_spreadsheet(
    filename: str,
    content: bytes,
    sheet_name: str,
    header_row: int,
    doc_type: str,
    column_map: dict[str, str],
    max_rows: int = 5000,
) -> list[dict[str, Any]]:
    """Parse mapped CSV/XLSX rows into grouped document payloads with row/sheet provenance."""
    if header_row < 1:
        raise ValueError("header_row must be >= 1.")
    if max_rows < 1:
        raise ValueError("max_rows must be >= 1.")

    ext = Path(filename or "").suffix.lower()
    if ext == ".csv":
        rows, formula_cells = _read_csv_rows(content)
        effective_sheet = sheet_name or "CSV"
        if formula_cells:
            formula_cells = {
                (effective_sheet, r, c): v for (_, r, c), v in formula_cells.items()
            }
    elif ext == ".xlsx":
        sheet_names, sheets_rows, formula_cells = _read_xlsx_sheets(
            content, max_rows_per_sheet=header_row + max_rows + 5
        )
        if sheet_name not in sheet_names:
            raise ValueError(f"Sheet '{sheet_name}' not found in workbook ({sheet_names}).")
        rows = sheets_rows[sheet_name]
        effective_sheet = sheet_name
    else:
        raise ValueError(f"Unsupported spreadsheet extension '{ext}'.")

    if header_row > len(rows):
        return []

    raw_headers = rows[header_row - 1]
    headers = [str(h) if h is not None else "" for h in raw_headers]
    norm_col_map = _normalize_column_map(column_map, headers)
    header_idx_by_norm = {_norm_header(h): idx for idx, h in enumerate(headers)}
    field_col_idx: dict[str, int] = {}
    for canonical, src_col in norm_col_map.items():
        idx = header_idx_by_norm.get(_norm_header(src_col))
        if idx is not None:
            field_col_idx[canonical] = idx

    data_rows = rows[header_row:]
    non_empty_count = sum(
        1 for r in data_rows if any(c is not None and str(c).strip() != "" for c in r)
    )
    if non_empty_count > max_rows:
        raise ValueError(
            f"Spreadsheet contains {non_empty_count} data rows, exceeding max_rows={max_rows}."
        )

    doc_type_u = (doc_type or "UNKNOWN").upper()
    grouped: dict[str, dict[str, Any]] = {}

    for offset, row in enumerate(data_rows, start=1):
        source_row = header_row + offset
        if not any(c is not None and str(c).strip() != "" for c in row):
            continue

        row_warnings: list[dict[str, Any]] = []
        row_formula_warnings: list[dict[str, Any]] = []
        row_date_warnings: list[dict[str, Any]] = []
        row_decimal_warnings: list[dict[str, Any]] = []
        row_unit_warnings: list[dict[str, Any]] = []
        needs_confirmation = False

        # Scan all cells in the row for formula payloads even in unmapped columns.
        for c_idx in range(len(row)):
            f_str = formula_cells.get((effective_sheet, source_row, c_idx + 1))
            if f_str is None and row[c_idx] is not None and is_formula_like(row[c_idx]):
                f_str = str(row[c_idx])
            if f_str is not None:
                needs_confirmation = True
                col_hdr = headers[c_idx] if c_idx < len(headers) else f"Col {c_idx + 1}"
                fw = {
                    "code": "FORMULA_CELL_DETECTED",
                    "sheet": effective_sheet,
                    "row": source_row,
                    "column": c_idx + 1,
                    "header": col_hdr,
                    "value": f_str,
                    "message": (
                        f"Formula cell blocked at {effective_sheet} row {source_row} "
                        f"({col_hdr}): {f_str}"
                    ),
                }
                row_formula_warnings.append(fw)
                row_warnings.append(fw)

        def _text(field: str, _row: list[str | None] = row, _srow: int = source_row) -> str | None:
            return _row_safe_text(
                _row, field_col_idx, formula_cells, effective_sheet, _srow, field
            )

        def _dec(
            field: str,
            min_places: int = 2,
            required: bool = False,
            _row: list[str | None] = row,
            _srow: int = source_row,
            _dec_w: list[dict[str, Any]] = row_decimal_warnings,
            _all_w: list[dict[str, Any]] = row_warnings,
        ) -> tuple[str | None, str | None]:
            nonlocal needs_confirmation
            val, raw_s, dw = _row_decimal(
                _row,
                field_col_idx,
                formula_cells,
                effective_sheet,
                _srow,
                field,
                min_places=min_places,
                required=required,
            )
            idx_c = field_col_idx.get(field)
            if idx_c is not None and (effective_sheet, _srow, idx_c + 1) in formula_cells:
                needs_confirmation = True
            if dw is not None:
                needs_confirmation = True
                _dec_w.append(dw)
                _all_w.append(dw)
            return val, raw_s

        doc_num_raw = _text("doc_number")
        po_ref_raw = _text("po_reference")
        if doc_type_u == "PO" and not po_ref_raw and doc_num_raw:
            po_ref_raw = doc_num_raw

        supplier_raw = _text("supplier_name")
        gstin_raw = _text("gstin")
        currency_raw = (_text("currency") or "INR").upper()
        doc_date_raw = _text("doc_date")
        doc_date_iso: str | None = None
        date_ambig = False
        if doc_date_raw:
            doc_date_iso, parsed_ambig = parse_date_safe(doc_date_raw)
            if parsed_ambig or doc_date_iso is None:
                needs_confirmation = True
                date_ambig = True
                dw = {
                    "code": "AMBIGUOUS_DATE" if parsed_ambig else "INVALID_DATE",
                    "sheet": effective_sheet,
                    "row": source_row,
                    "field": "doc_date",
                    "value": doc_date_raw,
                    "message": (
                        f"{'Ambiguous' if parsed_ambig else 'Invalid'} date "
                        f"'{doc_date_raw}' at {effective_sheet} row {source_row}."
                    ),
                }
                row_date_warnings.append(dw)
                row_warnings.append(dw)

        sku_raw = _text("sku")
        desc_raw = _text("description")
        hsn_code = _text("hsn_code")
        unit_raw = _text("unit")
        if "unit" in field_col_idx and not unit_raw:
            needs_confirmation = True
            uw = {
                "code": "MISSING_UNIT",
                "sheet": effective_sheet,
                "row": source_row,
                "field": "unit",
                "value": None,
                "message": f"Missing unit at {effective_sheet} row {source_row}.",
            }
            row_unit_warnings.append(uw)
            row_warnings.append(uw)

        qty_str, qty_raw = _dec("quantity", min_places=0, required=("quantity" in field_col_idx))
        rate_required = doc_type_u in ("PO", "INVOICE") and "unit_price" in field_col_idx
        rate_str, rate_raw = _dec("unit_price", min_places=2, required=rate_required)
        disc_str, _ = _dec("discount_amount", min_places=2, required=False)
        tax_str, _ = _dec("tax_amount", min_places=2, required=False)
        line_total_str, _ = _dec("line_total", min_places=2, required=False)
        if line_total_str is None and "line_total" not in field_col_idx and qty_str and rate_str:
            q_d = parse_decimal_strict(qty_str)
            r_d = parse_decimal_strict(rate_str)
            if q_d is not None and r_d is not None:
                line_total_str = format_decimal_str(q_d * r_d, min_places=2)

        ev_text = _text("event_type")
        event_type = (ev_text or ("ACCEPTED" if doc_type_u == "GRN" else "")) or None

        group_key = doc_num_raw if doc_num_raw is not None else f"__ROW_{source_row}"
        if group_key not in grouped:
            if doc_num_raw is None:
                w_missing = {
                    "code": "MISSING_DOC_NUMBER",
                    "sheet": effective_sheet,
                    "row": source_row,
                    "field": "doc_number",
                    "value": None,
                    "message": f"Missing doc_number at {effective_sheet} row {source_row}.",
                }
                row_warnings.append(w_missing)
                needs_confirmation = True

            subtotal_str, _ = _dec("subtotal", min_places=2, required=False)
            cgst_str, _ = _dec("cgst_amount", min_places=2, required=False)
            sgst_str, _ = _dec("sgst_amount", min_places=2, required=False)
            igst_str, _ = _dec("igst_amount", min_places=2, required=False)
            other_str, _ = _dec("other_charges", min_places=2, required=False)
            stated_tax_str, _ = _dec("stated_tax_total", min_places=2, required=False)
            grand_total_str, _ = _dec("grand_total", min_places=2, required=False)

            grouped[group_key] = {
                "doc_type": doc_type_u,
                "is_cancelled": doc_type_u == "CANCELLED",
                "needs_ocr": False,
                "weak_ocr": False,
                "extraction_method": "spreadsheet",
                "raw_supplier_name": supplier_raw,
                "raw_gstin": gstin_raw,
                "doc_number_raw": doc_num_raw,
                "doc_date_raw": doc_date_raw,
                "doc_date_iso": doc_date_iso,
                "date_ambiguous": date_ambig,
                "po_reference_raw": po_ref_raw,
                "currency": currency_raw,
                "subtotal": subtotal_str,
                "discount_amount": disc_str,
                "cgst_amount": cgst_str,
                "sgst_amount": sgst_str,
                "igst_amount": igst_str,
                "other_charges": other_str,
                "stated_tax_total": stated_tax_str,
                "grand_total": grand_total_str,
                "source_sheet": effective_sheet,
                "source_row": source_row,
                "source_page": None,
                "source_bbox_json": None,
                "lines": [],
                "warnings": [],
                "formula_warnings": [],
                "date_warnings": [],
                "decimal_warnings": [],
                "unit_warnings": [],
            }

        doc_payload = grouped[group_key]
        if not doc_payload["raw_supplier_name"] and supplier_raw:
            doc_payload["raw_supplier_name"] = supplier_raw
        if not doc_payload["raw_gstin"] and gstin_raw:
            doc_payload["raw_gstin"] = gstin_raw
        if not doc_payload["po_reference_raw"] and po_ref_raw:
            doc_payload["po_reference_raw"] = po_ref_raw
        if not doc_payload["doc_date_raw"] and doc_date_raw:
            doc_payload["doc_date_raw"] = doc_date_raw
            doc_payload["doc_date_iso"] = doc_date_iso
            doc_payload["date_ambiguous"] = date_ambig
        for tot_field in (
            "subtotal",
            "cgst_amount",
            "sgst_amount",
            "igst_amount",
            "other_charges",
            "stated_tax_total",
            "grand_total",
        ):
            if doc_payload[tot_field] is None:
                val_tot, _ = _dec(tot_field, min_places=2, required=False)
                if val_tot is not None:
                    doc_payload[tot_field] = val_tot

        line_num = len(doc_payload["lines"]) + 1
        doc_payload["lines"].append(
            {
                "line_number": line_num,
                "sku_raw": sku_raw,
                "description_raw": desc_raw,
                "hsn_code": hsn_code,
                "event_type": event_type,
                "quantity": qty_str,
                "quantity_raw": qty_raw,
                "unit_raw": unit_raw,
                "unit_price": rate_str,
                "unit_price_raw": rate_raw,
                "discount_amount": disc_str,
                "tax_amount": tax_str,
                "line_total": line_total_str,
                "source_page": None,
                "source_sheet": effective_sheet,
                "source_row": source_row,
                "source_bbox_json": None,
                "confidence": 1.0,
                "needs_confirmation": needs_confirmation,
                "warnings": [w["message"] for w in row_warnings],
            }
        )
        doc_payload["warnings"].extend(row_warnings)
        doc_payload["formula_warnings"].extend(row_formula_warnings)
        doc_payload["date_warnings"].extend(row_date_warnings)
        doc_payload["decimal_warnings"].extend(row_decimal_warnings)
        doc_payload["unit_warnings"].extend(row_unit_warnings)

    return list(grouped.values())

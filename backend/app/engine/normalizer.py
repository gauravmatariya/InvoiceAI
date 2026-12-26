"""Deterministic normalization and parsing helpers for InvoiceAI."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, NamedTuple

_MONTH_MAP: dict[str, int] = {
    "JAN": 1,
    "JANUARY": 1,
    "FEB": 2,
    "FEBRUARY": 2,
    "MAR": 3,
    "MARCH": 3,
    "APR": 4,
    "APRIL": 4,
    "MAY": 5,
    "JUN": 6,
    "JUNE": 6,
    "JUL": 7,
    "JULY": 7,
    "AUG": 8,
    "AUGUST": 8,
    "SEP": 9,
    "SEPT": 9,
    "SEPTEMBER": 9,
    "OCT": 10,
    "OCTOBER": 10,
    "NOV": 11,
    "NOVEMBER": 11,
    "DEC": 12,
    "DECEMBER": 12,
}

_UNIT_ALIASES: dict[str, str] = {
    "PC": "PCS",
    "PCS": "PCS",
    "PIECE": "PCS",
    "PIECES": "PCS",
    "EA": "PCS",
    "EACH": "PCS",
    "NO": "PCS",
    "NOS": "PCS",
    "UNIT": "PCS",
    "UNITS": "PCS",
    "CTN": "CTN",
    "CTNS": "CTN",
    "CARTON": "CTN",
    "CARTONS": "CTN",
    "CRTN": "CTN",
    "BOX": "BOX",
    "BOXES": "BOX",
    "BX": "BOX",
    "KG": "KG",
    "KGS": "KG",
    "KILOGRAM": "KG",
    "KILOGRAMS": "KG",
    "KILO": "KG",
    "KILOS": "KG",
    "G": "GM",
    "GM": "GM",
    "GMS": "GM",
    "GRAM": "GM",
    "GRAMS": "GM",
    "M": "MTR",
    "MTR": "MTR",
    "MTRS": "MTR",
    "METER": "MTR",
    "METERS": "MTR",
    "METRE": "MTR",
    "METRES": "MTR",
    "MM": "MM",
    "CM": "CM",
    "SET": "SET",
    "SETS": "SET",
    "L": "LTR",
    "LTR": "LTR",
    "LTRS": "LTR",
    "LITER": "LTR",
    "LITERS": "LTR",
    "LITRE": "LTR",
    "LITRES": "LTR",
    "ML": "ML",
    "PR": "PAIR",
    "PAIR": "PAIR",
    "PAIRS": "PAIR",
    "PKT": "PKT",
    "PKTS": "PKT",
    "PACKET": "PKT",
    "PACKETS": "PKT",
    "PACK": "PKT",
    "PACKS": "PKT",
    "BAG": "BAG",
    "BAGS": "BAG",
    "RL": "ROLL",
    "ROLL": "ROLL",
    "ROLLS": "ROLL",
    "DRM": "DRUM",
    "DRUM": "DRUM",
    "DRUMS": "DRUM",
    "TON": "TON",
    "TONS": "TON",
    "MT": "TON",
    "DOZ": "DOZ",
    "DZ": "DOZ",
    "DOZEN": "DOZ",
    "DOZENS": "DOZ",
    "SQM": "SQM",
    "SQFT": "SQFT",
}

_EMPTY_NUM_TOKENS = {"", "-", "--", "---", "N/A", "NA", "NULL", "NONE", "NIL"}

_UNGROUPED_RE = re.compile(r"^(?:\d+(?:\.\d+)?|\.\d+)$")
_INDIAN_GROUPED_RE = re.compile(r"^\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d+)?$")
_WESTERN_GROUPED_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")

_CURRENCY_PREFIX_RE = re.compile(r"^(?:INR|RS\.?|USD|EUR|GBP|[₹$€£])\s*", re.IGNORECASE)
_CURRENCY_SUFFIX_RE = re.compile(r"\s*(?:INR|RS\.?|USD|EUR|GBP|[₹$€£])$", re.IGNORECASE)

_GSTIN_RE = re.compile(r"^(0[1-9]|[12][0-9]|3[0-8]|97|99)[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


class DateParseResult(NamedTuple):
    """Structured result of explicit date parsing."""

    parsed_date: date | None
    date_ambiguous: bool
    reason: str | None = None


def normalize_whitespace_upper(val: str | None) -> str:
    """Collapse whitespace runs and convert text to uppercase."""
    if val is None:
        return ""
    return " ".join(str(val).split()).upper()


def normalize_doc_number(val: str | None) -> str:
    """Normalize document/PO/GRN numbers while strictly preserving leading zeros."""
    if val is None:
        return ""
    collapsed = normalize_whitespace_upper(val)
    if not collapsed:
        return ""
    return re.sub(r"\s*([/-])\s*", r"\1", collapsed)


def normalize_sku(val: str | None) -> str:
    """Normalize SKU codes cleanly without dropping meaningful separators or leading zeros."""
    return normalize_doc_number(val)


def normalize_supplier_name(val: str | None) -> str:
    """Normalize supplier display names for deterministic org-level deduplication."""
    if val is None:
        return ""
    text = str(val).upper()
    text = re.sub(r"\s*&\s*", " AND ", text)
    text = re.sub(r"[.,'\"()]+", " ", text)
    text = " ".join(text.split())
    text = re.sub(r"\bPRIVATE\s+LIMITED\b", "PVT LTD", text)
    text = re.sub(r"\bPVT\s+LIMITED\b", "PVT LTD", text)
    text = re.sub(r"\bPRIVATE\s+LTD\b", "PVT LTD", text)
    text = re.sub(r"\bLIMITED\b", "LTD", text)
    return " ".join(text.split())


def normalize_gstin(gstin: str | None) -> str | None:
    """Strip whitespace and uppercase a GSTIN, returning None when blank."""
    if gstin is None:
        return None
    cleaned = re.sub(r"\s+", "", str(gstin)).upper()
    return cleaned or None


def validate_gstin(gstin: str | None) -> bool:
    """Validate 15-character Indian GSTIN structural format and state code."""
    cleaned = normalize_gstin(gstin)
    if not cleaned or len(cleaned) != 15:
        return False
    return bool(_GSTIN_RE.match(cleaned))


def parse_indian_decimal(raw: Any) -> tuple[Decimal | None, str | None]:
    """Parse Indian/standard numeric strings into Decimal.

    Never silently returns Decimal(0) on empty, corrupt, or ambiguous inputs.
    """
    if raw is None:
        return None, "empty_value"

    if isinstance(raw, bool):
        return None, "invalid_boolean"

    if isinstance(raw, Decimal):
        if raw.is_nan() or raw.is_infinite():
            return None, "invalid_decimal"
        return raw, None

    if isinstance(raw, int):
        return Decimal(raw), None

    if isinstance(raw, float):
        if math.isnan(raw) or math.isinf(raw):
            return None, "invalid_float"
        return Decimal(str(raw)), None

    if not isinstance(raw, str):
        return None, f"unsupported_type:{type(raw).__name__}"

    text = raw.strip()
    if text.upper() in _EMPTY_NUM_TOKENS:
        return None, "empty_value"

    negative = False
    if text.startswith("(") and text.endswith(")"):
        inner = text[1:-1].strip()
        if not inner:
            return None, "empty_value"
        negative = True
        text = inner

    # Strip optional leading sign, currency symbol/code, and optional sign after currency.
    sign_seen = False
    if text[0] in ("+", "-"):
        sign_seen = True
        if text[0] == "-":
            negative = not negative
        text = text[1:].strip()

    stripped_currency = _CURRENCY_PREFIX_RE.sub("", text, count=1).strip()
    if stripped_currency != text:
        text = stripped_currency
        if text and text[0] in ("+", "-"):
            if sign_seen:
                return None, "multiple_signs"
            sign_seen = True
            if text[0] == "-":
                negative = not negative
            text = text[1:].strip()

    text = _CURRENCY_SUFFIX_RE.sub("", text).strip()
    if not text or text.upper() in _EMPTY_NUM_TOKENS:
        return None, "empty_value"

    if any(ch.isspace() for ch in text):
        return None, "ambiguous_whitespace_in_number"

    if not re.fullmatch(r"[0-9.,]+", text):
        return None, "corrupt_number_format"

    if text.count(".") > 1:
        return None, "corrupt_multiple_decimals"

    if "," in text:
        if not (_INDIAN_GROUPED_RE.match(text) or _WESTERN_GROUPED_RE.match(text)):
            return None, "ambiguous_or_invalid_grouping"
    elif not _UNGROUPED_RE.match(text):
        return None, "corrupt_number_format"

    cleaned = text.replace(",", "")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None, "invalid_decimal_operation"

    if value.is_nan() or value.is_infinite():
        return None, "invalid_decimal"

    if negative and value != Decimal("0"):
        value = -value
    return value, None


def _build_date(year: int, month: int, day: int) -> DateParseResult:
    try:
        return DateParseResult(date(year, month, day), False, None)
    except ValueError:
        return DateParseResult(None, False, "invalid_calendar_date")


def parse_date_explicit(raw: str | date | datetime | None) -> DateParseResult:
    """Parse explicit unambiguous dates; flag date_ambiguous=True on DD/MM vs MM/DD ambiguity."""
    if raw is None:
        return DateParseResult(None, False, "empty_date")
    if isinstance(raw, datetime):
        return DateParseResult(raw.date(), False, None)
    if isinstance(raw, date):
        return DateParseResult(raw, False, None)

    text = " ".join(str(raw).strip().split())
    if not text or text.upper() in _EMPTY_NUM_TOKENS:
        return DateParseResult(None, False, "empty_date")

    # 1. ISO YYYY-MM-DD (optionally with YYYY/MM/DD or ISO timestamp suffix)
    iso_match = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s].*)?$", text)
    if iso_match:
        return _build_date(
            int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))
        )

    # 2. Named month: DD-MMM-YYYY / DD MMM YYYY / DD/MMM/YYYY / DD-MMM-YY
    dmy_alpha = re.match(r"^(\d{1,2})[\s./-]+([A-Za-z]{3,9})[\s./-]+(\d{2}|\d{4})$", text)
    if dmy_alpha:
        day = int(dmy_alpha.group(1))
        month = _MONTH_MAP.get(dmy_alpha.group(2).upper())
        year_raw = dmy_alpha.group(3)
        year = 2000 + int(year_raw) if len(year_raw) == 2 else int(year_raw)
        if month is None:
            return DateParseResult(None, False, "unknown_month_name")
        return _build_date(year, month, day)

    # 3. Named month: MMM DD, YYYY / MMM DD YYYY
    mdy_alpha = re.match(r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$", text)
    if mdy_alpha:
        month = _MONTH_MAP.get(mdy_alpha.group(1).upper())
        day = int(mdy_alpha.group(2))
        year = int(mdy_alpha.group(3))
        if month is None:
            return DateParseResult(None, False, "unknown_month_name")
        return _build_date(year, month, day)

    # 4. Numeric DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY
    num_4yr = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$", text)
    if num_4yr:
        p1, p2, year = int(num_4yr.group(1)), int(num_4yr.group(2)), int(num_4yr.group(3))
        if p1 == 0 or p2 == 0:
            return DateParseResult(None, False, "invalid_calendar_date")
        if p1 > 12 and p2 <= 12:
            return _build_date(year, p2, p1)
        if p2 > 12 and p1 <= 12:
            return _build_date(year, p1, p2)
        if p1 <= 12 and p2 <= 12:
            if p1 == p2:
                return _build_date(year, p1, p2)
            return DateParseResult(None, True, "ambiguous_day_month")
        return DateParseResult(None, False, "invalid_calendar_date")

    # 5. Numeric 2-digit year like 04/05/25 or 14-11-25 is inherently ambiguous
    num_2yr = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2})$", text)
    if num_2yr:
        return DateParseResult(None, True, "ambiguous_two_digit_year_date")

    return DateParseResult(None, False, "unrecognized_date_format")


def compute_indian_fy(d: date | None, fallback_text: str | None = None) -> str | None:
    """Compute April-to-March Indian financial year string (e.g. '2025-26')."""
    if d is not None:
        start_year = d.year if d.month >= 4 else d.year - 1
        end_short = (start_year + 1) % 100
        return f"{start_year}-{end_short:02d}"

    if not fallback_text:
        return None

    upper = normalize_whitespace_upper(fallback_text)

    # Full year range e.g. "2025-26" or "2025-2026"
    for match in re.finditer(r"(?<!\d)(20\d{2})\s*[-/]\s*(?:20)?(\d{2})(?!\d)", upper):
        y1 = int(match.group(1))
        y2 = int(match.group(2))
        if y2 == (y1 + 1) % 100:
            return f"{y1}-{y2:02d}"

    # Short FY token e.g. "FY 25-26", "APF/25-26/001"
    for match in re.finditer(r"(?:FY\s*|/)(\d{2})-(\d{2})(?=/|\b)", upper):
        y1 = int(match.group(1))
        y2 = int(match.group(2))
        if y2 == (y1 + 1) % 100:
            return f"20{y1:02d}-{y2:02d}"

    return None


def normalize_unit(raw: str | None) -> str:
    """Normalize measurement/packaging units to canonical codes (PCS, CTN, BOX, KG, etc.)."""
    if raw is None:
        return ""
    cleaned = re.sub(r"[.\s]+", " ", str(raw).strip()).upper().strip()
    if not cleaned:
        return ""
    if cleaned in _UNIT_ALIASES:
        return _UNIT_ALIASES[cleaned]
    compact = cleaned.replace(" ", "")
    return _UNIT_ALIASES.get(compact, compact)


def extract_sku_attributes(text: str | None) -> dict[str, list[str]]:
    """Extract normalized dimensions, thread sizes, grades, and materials for SKU compatibility."""
    empty: dict[str, list[str]] = {
        "dimensions": [],
        "threads": [],
        "grades": [],
        "materials": [],
    }
    if not text:
        return empty

    upper = normalize_whitespace_upper(text)
    threads: set[str] = set()
    dimensions: set[str] = set()
    grades: set[str] = set()
    materials: set[str] = set()

    # Metric thread sizes e.g. M8, M10, M12 (including M8x30, FAST-M10-304)
    for match in re.finditer(r"(?<![A-Z0-9])(M\d+(?:\.\d+)?)(?=(?:[X×*/-]|MM|\b|$))", upper):
        threads.add(match.group(1))
        dimensions.add(match.group(1))

    # Millimeter dimensions e.g. 8mm, 10 mm, 25MM, 40mm
    for match in re.finditer(r"(?<![A-Z0-9])(\d+(?:\.\d+)?)\s*MM(?![A-Z0-9])", upper):
        dim = f"{match.group(1)}MM"
        dimensions.add(dim)

    # Stainless steel & industrial grades e.g. 304, 316, 316L, SS 304, EN8, 8.8
    for match in re.finditer(
        r"(?<![A-Z0-9])(?:SS[-\s]?)?(304L?|316L?|202|410|430)(?![A-Z0-9])", upper
    ):
        grades.add(match.group(1))
        if "SS" in match.group(0):
            materials.add("SS")

    for match in re.finditer(r"(?<![A-Z0-9])(EN\d+|IS\s*2062|A105)(?![A-Z0-9])", upper):
        grades.add(match.group(1).replace(" ", ""))

    # Material tokens
    for mat_tok, canon in (
        ("SS", "SS"),
        ("STAINLESS", "SS"),
        ("BRASS", "BRASS"),
        ("COPPER", "COPPER"),
        ("NITRILE", "NITRILE"),
        ("VITON", "VITON"),
        ("PTFE", "PTFE"),
        ("MILD STEEL", "MS"),
        ("MS", "MS"),
        ("ALUMINIUM", "ALUMINIUM"),
        ("ALUMINUM", "ALUMINIUM"),
    ):
        if re.search(rf"(?<![A-Z0-9]){re.escape(mat_tok)}(?![A-Z0-9])", upper):
            materials.add(canon)

    return {
        "dimensions": sorted(dimensions),
        "threads": sorted(threads),
        "grades": sorted(grades),
        "materials": sorted(materials),
    }


def are_attributes_compatible(
    attrs_a: dict[str, list[str]], attrs_b: dict[str, list[str]]
) -> tuple[bool, list[str]]:
    """Check whether extracted SKU/description attributes are mutually compatible."""
    conflicts: list[str] = []

    threads_a = set(attrs_a.get("threads", []))
    threads_b = set(attrs_b.get("threads", []))
    if threads_a and threads_b and not (threads_a & threads_b):
        conflicts.append(
            f"thread_mismatch:{','.join(sorted(threads_a))}!={','.join(sorted(threads_b))}"
        )

    mm_a = {d for d in attrs_a.get("dimensions", []) if d.endswith("MM")}
    mm_b = {d for d in attrs_b.get("dimensions", []) if d.endswith("MM")}
    if mm_a and mm_b and not (mm_a & mm_b):
        conflicts.append(f"dimension_mismatch:{','.join(sorted(mm_a))}!={','.join(sorted(mm_b))}")

    grades_a = set(attrs_a.get("grades", []))
    grades_b = set(attrs_b.get("grades", []))
    if grades_a and grades_b and not (grades_a & grades_b):
        conflicts.append(
            f"grade_mismatch:{','.join(sorted(grades_a))}!={','.join(sorted(grades_b))}"
        )

    mats_a = set(attrs_a.get("materials", []))
    mats_b = set(attrs_b.get("materials", []))
    if mats_a and mats_b and not (mats_a & mats_b):
        conflicts.append(
            f"material_mismatch:{','.join(sorted(mats_a))}!={','.join(sorted(mats_b))}"
        )

    return len(conflicts) == 0, conflicts

"""Upload security validation, formula neutralization, and shared parsing helpers."""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pypdf
from PIL import Image
from pypdf.errors import PdfReadError, PdfStreamError

DEFAULT_MAX_BYTES = 4_194_304
DEFAULT_MAX_PDF_PAGES = 25
DEFAULT_MAX_ZIP_UNCOMPRESSED_BYTES = 31_457_280
MAX_ZIP_ENTRIES = 2000

_FORMULA_PREFIX_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")
_SIGNED_NUMBER_RE = re.compile(r"^[+-]?\d[\d,]*(?:\.\d+)?$")
_PHONE_LIKE_RE = re.compile(r"^\+\d{1,3}[\s-]?\d[\d\s-]{5,}$")
_FORMULA_BODY_TRIGGER_RE = re.compile(
    r"^(?:[=@]|[+-]\s*(?:[A-Za-z_][A-Za-z0-9_.]*\s*[\(\|!]|[0-9]+(?:\.[0-9]+)?\s*[+\-*/=]))"
)

_UNIT_CANONICAL_MAP: dict[str, str] = {
    "PC": "PCS",
    "PCS": "PCS",
    "PCE": "PCS",
    "PIECE": "PCS",
    "PIECES": "PCS",
    "NO": "PCS",
    "NOS": "PCS",
    "UNIT": "PCS",
    "UNITS": "PCS",
    "EA": "PCS",
    "EACH": "PCS",
    "NUM": "PCS",
    "BOX": "BOX",
    "BOXES": "BOX",
    "BX": "BOX",
    "CTN": "CTN",
    "CARTON": "CTN",
    "CARTONS": "CTN",
    "CASE": "CTN",
    "CASES": "CTN",
    "PKT": "PKT",
    "PACK": "PKT",
    "PACKS": "PKT",
    "PACKET": "PKT",
    "PACKETS": "PKT",
    "BAG": "BAG",
    "BAGS": "BAG",
    "SET": "SET",
    "SETS": "SET",
    "PAIR": "PAIR",
    "PAIRS": "PAIR",
    "ROLL": "ROLL",
    "ROLLS": "ROLL",
    "DOZ": "DOZ",
    "DOZEN": "DOZ",
    "KG": "KG",
    "KGS": "KG",
    "KILOGRAM": "KG",
    "KILOGRAMS": "KG",
    "G": "GM",
    "GM": "GM",
    "GMS": "GM",
    "GRAM": "GM",
    "GRAMS": "GM",
    "MT": "MT",
    "TON": "MT",
    "TONS": "MT",
    "M": "MTR",
    "MTR": "MTR",
    "MTRS": "MTR",
    "METER": "MTR",
    "METERS": "MTR",
    "METRE": "MTR",
    "METRES": "MTR",
    "FT": "FT",
    "FEET": "FT",
    "MM": "MM",
    "CM": "CM",
    "L": "LTR",
    "LTR": "LTR",
    "LTRS": "LTR",
    "LITER": "LTR",
    "LITERS": "LTR",
    "LITRE": "LTR",
    "LITRES": "LTR",
    "ML": "ML",
}

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_EXTENSION_MIME_MAP: dict[str, str] = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_BINARY_MAGIC_PREFIXES = (
    b"%PDF-",
    b"PK\x03\x04",
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"MZ",
    b"\x7fELF",
)


@dataclass
class ValidationResult:
    """Structured result of upload byte and format validation."""

    is_valid: bool
    mime_type: str
    extension: str
    page_count: int = 1
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[str] = field(default_factory=list)


def neutralize_formula_cell(value: str | None) -> str:
    """Prefix spreadsheet formula leaders with a single quote for safe CSV export."""
    if value is None:
        return ""
    text = str(value)
    if not text:
        return text
    if text[0] in _FORMULA_PREFIX_TRIGGERS:
        return f"'{text}"
    stripped = text.lstrip(" ")
    if stripped and stripped[0] in ("=", "+", "-", "@"):
        return f"'{text}"
    return text


def is_formula_like(value: str | None) -> bool:
    """Return True if a spreadsheet cell value looks like an executable formula or DDE payload."""
    if value is None:
        return False
    text = str(value)
    stripped = text.strip()
    if not stripped:
        return False
    if stripped[0] == "'":
        return False
    if stripped[0] in ("=", "@"):
        return True
    if stripped[0] in ("+", "-"):
        if _SIGNED_NUMBER_RE.match(stripped) or _PHONE_LIKE_RE.match(stripped):
            return False
        if "|" in stripped or "!" in stripped or "(" in stripped or "=" in stripped:
            return True
        if _FORMULA_BODY_TRIGGER_RE.match(stripped):
            return True
        # Catch expressions such as "+1+1" or "-2+3" or "+CMD"
        if re.search(r"[+\-*/]", stripped[1:]) or re.match(r"^[+-]\s*[A-Za-z_]", stripped):
            return True
    return False


def normalize_unit(raw: str | None) -> str | None:
    """Normalize a raw unit label into a canonical InvoiceAI unit code."""
    if raw is None:
        return None
    cleaned = re.sub(r"[^A-Za-z]", "", str(raw)).upper()
    if not cleaned:
        return None
    return _UNIT_CANONICAL_MAP.get(cleaned, cleaned)


def normalize_sku(raw: str | None) -> str:
    """Normalize SKU string while keeping meaningful alphanumeric separators uniform."""
    if not raw:
        return ""
    cleaned = re.sub(r"\s+", "", str(raw).strip().upper())
    return cleaned


def parse_decimal_strict(raw: Any) -> Decimal | None:
    """Parse a numeric value into Decimal strictly; return None if missing or invalid."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, Decimal):
        return raw if raw.is_finite() else None
    if isinstance(raw, int):
        return Decimal(raw)
    if isinstance(raw, float):
        if raw != raw or raw in (float("inf"), float("-inf")):
            return None
        return Decimal(str(raw))

    text = str(raw).strip()
    if not text:
        return None
    # Reject ambiguous OCR or placeholder characters instead of guessing digits.
    if any(ch in text for ch in ("?", "\ufffd", "~", "*", "x", "X")):
        return None
    cleaned = text
    for sym in (",", "₹", "$", "€", "£"):
        cleaned = cleaned.replace(sym, "")
    cleaned = re.sub(r"^(?:INR|USD|EUR|GBP|RS\.?)\s*", "", cleaned, flags=re.IGNORECASE).strip()
    if not cleaned:
        return None
    if not re.match(r"^[+-]?\d+(?:\.\d+)?$", cleaned):
        return None
    try:
        dec = Decimal(cleaned)
        return dec if dec.is_finite() else None
    except InvalidOperation:
        return None


def format_decimal_str(value: Decimal | None, min_places: int = 2) -> str | None:
    """Format Decimal into exact string without scientific notation."""
    if value is None:
        return None
    normalized = format(value, "f")
    if "." in normalized:
        whole, frac = normalized.split(".", 1)
        frac = frac.rstrip("0")
        if min_places > 0 and len(frac) < min_places:
            frac = frac.ljust(min_places, "0")
        return f"{whole}.{frac}" if frac else whole
    if min_places > 0:
        return f"{normalized}.{'0' * min_places}"
    return normalized


def parse_date_safe(raw: str | None) -> tuple[str | None, bool]:
    """Parse date strings without silently guessing ambiguous DD/MM vs MM/DD dates.

    Returns (iso_yyyy_mm_dd_or_None, date_ambiguous).
    """
    if raw is None:
        return None, False
    text = str(raw).strip()
    if not text:
        return None, False

    # ISO YYYY-MM-DD or YYYY/MM/DD
    iso_match = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s].*)?$", text)
    if iso_match:
        y, m, d = int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))
        try:
            return date(y, m, d).isoformat(), False
        except ValueError:
            return None, True

    # Named month: 14-Nov-2025 or 14 Nov 2025
    dmy_alpha = re.match(r"^(\d{1,2})[-/\s]+([A-Za-z]{3,9})[-/,\s]+(\d{2,4})$", text)
    if dmy_alpha:
        d = int(dmy_alpha.group(1))
        month_dmy = _MONTH_NAMES.get(dmy_alpha.group(2).lower())
        y = int(dmy_alpha.group(3))
        if y < 100:
            y += 2000
        if month_dmy is not None:
            try:
                return date(y, month_dmy, d).isoformat(), False
            except ValueError:
                return None, True

    # Named month first: Nov 14, 2025
    mdy_alpha = re.match(r"^([A-Za-z]{3,9})[\s]+(\d{1,2}),?\s+(\d{2,4})$", text)
    if mdy_alpha:
        month_mdy = _MONTH_NAMES.get(mdy_alpha.group(1).lower())
        d = int(mdy_alpha.group(2))
        y = int(mdy_alpha.group(3))
        if y < 100:
            y += 2000
        if month_mdy is not None:
            try:
                return date(y, month_mdy, d).isoformat(), False
            except ValueError:
                return None, True

    # Numeric DD-MM-YYYY / MM-DD-YYYY / DD.MM.YYYY
    num_match = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", text)
    if num_match:
        p1, p2, y = int(num_match.group(1)), int(num_match.group(2)), int(num_match.group(3))
        if y < 100:
            y += 2000
        if p1 > 12 and 1 <= p2 <= 12:
            try:
                return date(y, p2, p1).isoformat(), False
            except ValueError:
                return None, True
        if p2 > 12 and 1 <= p1 <= 12:
            try:
                return date(y, p1, p2).isoformat(), False
            except ValueError:
                return None, True
        if 1 <= p1 <= 12 and 1 <= p2 <= 12:
            if p1 == p2:
                try:
                    return date(y, p2, p1).isoformat(), False
                except ValueError:
                    return None, True
            # Both valid as day and month and distinct -> ambiguous!
            return None, True

    return None, False


def decode_csv_bytes(content: bytes) -> tuple[str, str]:
    """Decode CSV bytes safely using UTF-8-SIG or CP1252, rejecting binary payloads."""
    if b"\x00" in content:
        raise ValueError("CSV contains null bytes and appears binary.")
    for prefix in _BINARY_MAGIC_PREFIXES:
        if content.startswith(prefix):
            raise ValueError("File content matches binary format rather than CSV.")

    encoding_used = "utf-8-sig"
    try:
        text = content.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        encoding_used = "cp1252"
        text = content.decode("cp1252", errors="strict")

    for ch in text:
        code = ord(ch)
        if code < 32 and ch not in ("\t", "\n", "\r", "\f"):
            raise ValueError("CSV contains disallowed binary control bytes.")
    return text, encoding_used


def _fail(
    extension: str,
    mime_type: str,
    error_code: str,
    error_message: str,
    page_count: int = 0,
) -> ValidationResult:
    return ValidationResult(
        is_valid=False,
        mime_type=mime_type,
        extension=extension,
        page_count=page_count,
        error_code=error_code,
        error_message=error_message,
    )


def _validate_pdf(
    content: bytes,
    extension: str,
    mime_type: str,
    max_pdf_pages: int,
) -> ValidationResult:
    if not content.startswith(b"%PDF-"):
        return _fail(
            extension,
            mime_type,
            "MAGIC_BYTE_MISMATCH",
            "File extension is .pdf but content does not start with %PDF- signature.",
        )
    try:
        reader = pypdf.PdfReader(io.BytesIO(content), strict=False)
    except (PdfReadError, PdfStreamError, ValueError, KeyError, IndexError) as exc:
        if b"/Encrypt" in content:
            return _fail(
                extension,
                mime_type,
                "PDF_ENCRYPTED",
                "Encrypted or password-protected PDF files cannot be processed.",
            )
        if len(content.strip()) < 64 or b"/Page" not in content:
            return _fail(
                extension,
                mime_type,
                "PDF_EMPTY",
                "PDF contains no pages or document root.",
            )
        return _fail(
            extension,
            mime_type,
            "PDF_CORRUPT",
            f"Malformed or unreadable PDF structure: {exc}",
        )

    if reader.is_encrypted:
        return _fail(
            extension,
            mime_type,
            "PDF_ENCRYPTED",
            "Encrypted or password-protected PDF files cannot be processed.",
        )

    try:
        page_count = len(reader.pages)
    except Exception as exc:
        return _fail(
            extension,
            mime_type,
            "PDF_CORRUPT",
            f"Unable to enumerate PDF pages: {exc}",
        )

    if page_count == 0:
        return _fail(
            extension,
            mime_type,
            "PDF_EMPTY",
            "PDF contains 0 pages.",
            page_count=0,
        )
    if page_count > max_pdf_pages:
        return _fail(
            extension,
            mime_type,
            "PDF_PAGE_LIMIT",
            f"PDF has {page_count} pages, exceeding the limit of {max_pdf_pages}.",
            page_count=page_count,
        )
    return ValidationResult(
        is_valid=True,
        mime_type=mime_type,
        extension=extension,
        page_count=page_count,
    )


def _validate_xlsx(
    content: bytes,
    extension: str,
    mime_type: str,
    max_zip_uncompressed_bytes: int,
) -> ValidationResult:
    if not content.startswith(b"PK\x03\x04"):
        return _fail(
            extension,
            mime_type,
            "MAGIC_BYTE_MISMATCH",
            "File extension is .xlsx but content does not have a valid ZIP/XLSX signature.",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                return _fail(
                    extension,
                    mime_type,
                    "ZIP_BOMB_LIMIT",
                    "XLSX archive contains an excessive number of ZIP entries.",
                )
            declared_total = sum(max(0, info.file_size) for info in infos)
            if declared_total > max_zip_uncompressed_bytes:
                return _fail(
                    extension,
                    mime_type,
                    "ZIP_BOMB_LIMIT",
                    f"XLSX uncompressed size ({declared_total} bytes) exceeds limit.",
                )

            names_lower = {info.filename.lower(): info for info in infos}
            if "[content_types].xml" not in names_lower or not any(
                n.startswith("xl/") for n in names_lower
            ):
                return _fail(
                    extension,
                    mime_type,
                    "MAGIC_BYTE_MISMATCH",
                    "ZIP archive is missing required XLSX workbook structure.",
                )

            for name_lower in names_lower:
                if "vbaproject" in name_lower or name_lower.endswith(".bin"):
                    return _fail(
                        extension,
                        mime_type,
                        "MACRO_WORKBOOK_REJECTED",
                        "Macro-enabled workbooks (vbaProject.bin) are rejected for security.",
                    )

            # Stream-read entries with bounded accumulator to defeat forged ZIP headers.
            actual_total = 0
            chunk_size = 65_536
            content_types_bytes = b""
            for info in infos:
                with zf.open(info, "r") as member:
                    buf = bytearray()
                    while True:
                        chunk = member.read(chunk_size)
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        if actual_total > max_zip_uncompressed_bytes:
                            return _fail(
                                extension,
                                mime_type,
                                "ZIP_BOMB_LIMIT",
                                "XLSX decompressed stream exceeded safe memory limit.",
                            )
                        if info.filename.lower() == "[content_types].xml":
                            buf.extend(chunk)
                    if info.filename.lower() == "[content_types].xml":
                        content_types_bytes = bytes(buf)

            if b"macroenabled" in content_types_bytes.lower():
                return _fail(
                    extension,
                    mime_type,
                    "MACRO_WORKBOOK_REJECTED",
                    "Macro-enabled spreadsheet content type is rejected.",
                )
    except zipfile.BadZipFile:
        return _fail(
            extension,
            mime_type,
            "MAGIC_BYTE_MISMATCH",
            "Corrupt or invalid XLSX ZIP container.",
        )

    return ValidationResult(
        is_valid=True,
        mime_type=mime_type,
        extension=extension,
        page_count=1,
    )


def _validate_image(content: bytes, extension: str, mime_type: str) -> ValidationResult:
    expected_fmt: str | None = None
    if extension == ".png":
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            return _fail(extension, mime_type, "MAGIC_BYTE_MISMATCH", "Invalid PNG magic header.")
        expected_fmt = "PNG"
    elif extension in (".jpg", ".jpeg"):
        if not content.startswith(b"\xff\xd8\xff"):
            return _fail(extension, mime_type, "MAGIC_BYTE_MISMATCH", "Invalid JPEG magic header.")
        expected_fmt = "JPEG"
    elif extension == ".webp":
        if not (len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"):
            return _fail(extension, mime_type, "MAGIC_BYTE_MISMATCH", "Invalid WEBP magic header.")
        expected_fmt = "WEBP"

    try:
        with Image.open(io.BytesIO(content)) as img:
            detected_fmt = (img.format or "").upper()
            img.verify()
        if expected_fmt and detected_fmt != expected_fmt:
            return _fail(
                extension,
                mime_type,
                "MAGIC_BYTE_MISMATCH",
                f"Expected {expected_fmt} image but detected {detected_fmt}.",
            )
    except Image.DecompressionBombError:
        return _fail(
            extension,
            mime_type,
            "IMAGE_PIXEL_LIMIT",
            "Image pixel dimensions exceed safe decompression limits.",
        )
    except Exception as exc:
        return _fail(
            extension,
            mime_type,
            "CORRUPT_IMAGE",
            f"Malformed or unreadable image payload: {exc}",
        )

    return ValidationResult(
        is_valid=True,
        mime_type=mime_type,
        extension=extension,
        page_count=1,
    )


def _validate_csv(content: bytes, extension: str, mime_type: str) -> ValidationResult:
    if b"\x00" in content:
        return _fail(
            extension,
            mime_type,
            "INVALID_CSV_BINARY",
            "CSV upload contains null bytes and appears to be binary.",
        )
    for prefix in _BINARY_MAGIC_PREFIXES:
        if content.startswith(prefix):
            return _fail(
                extension,
                mime_type,
                "MAGIC_BYTE_MISMATCH",
                "CSV extension does not match binary magic signature.",
            )
    try:
        text, _ = decode_csv_bytes(content)
    except (UnicodeDecodeError, ValueError) as exc:
        return _fail(
            extension,
            mime_type,
            "INVALID_CSV_ENCODING",
            f"CSV could not be decoded safely as UTF-8 or CP1252: {exc}",
        )
    if not text.strip():
        return _fail(extension, mime_type, "EMPTY_FILE", "CSV file contains no data.")
    return ValidationResult(
        is_valid=True,
        mime_type=mime_type,
        extension=extension,
        page_count=1,
    )


def validate_upload_bytes(
    filename: str,
    content: bytes,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_pdf_pages: int = DEFAULT_MAX_PDF_PAGES,
    max_zip_uncompressed_bytes: int = DEFAULT_MAX_ZIP_UNCOMPRESSED_BYTES,
) -> ValidationResult:
    """Validate upload bytes against size, extension, magic bytes, zip-bomb, and PDF guards."""
    ext = Path(filename or "").suffix.lower()
    mime_type = _EXTENSION_MIME_MAP.get(ext, "application/octet-stream")

    if not content:
        return _fail(ext, mime_type, "EMPTY_FILE", "Uploaded file is empty (0 bytes).")

    if len(content) > max_bytes:
        return _fail(
            ext,
            mime_type,
            "FILE_TOO_LARGE",
            f"File size ({len(content)} bytes) exceeds max allowed ({max_bytes} bytes).",
        )

    if ext in (".xlsm", ".xlsb", ".docm"):
        return _fail(
            ext,
            mime_type,
            "MACRO_WORKBOOK_REJECTED",
            f"Macro-enabled file extension {ext} is rejected.",
        )

    if ext not in _EXTENSION_MIME_MAP:
        return _fail(
            ext,
            mime_type,
            "UNSUPPORTED_EXTENSION",
            f"Unsupported file extension '{ext or '<none>'}'.",
        )

    if ext == ".pdf":
        return _validate_pdf(content, ext, mime_type, max_pdf_pages)
    if ext == ".xlsx":
        return _validate_xlsx(content, ext, mime_type, max_zip_uncompressed_bytes)
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        return _validate_image(content, ext, mime_type)
    return _validate_csv(content, ext, mime_type)

"""Duplicate detection across batches within an organization (pure core + DB loader)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.engine.normalizer import normalize_doc_number
from backend.app.models import DocumentHeader, Invoice, SourceFile

_REJECTED_FILE_STATUSES = {"REJECTED", "FAILED", "ERROR", "DELETED"}
_OCR_CONFUSABLES = str.maketrans({"O": "0", "I": "1", "L": "1"})


@dataclass(frozen=True)
class SourceFileCandidate:
    """Pure representation of a SourceFile for checksum deduplication."""

    source_file_id: str
    organization_id: str
    sha256_checksum: str
    status: str = "EXTRACTED"
    created_at: datetime | None = None
    invoice_id: str | None = None


@dataclass(frozen=True)
class DuplicateCheckCandidate:
    """Pure representation of an Invoice for workspace duplicate detection."""

    invoice_id: str
    organization_id: str
    source_file_id: str | None = None
    sha256_checksum: str | None = None
    file_status: str | None = None
    supplier_id: str | None = None
    doc_type: str = "INVOICE"
    doc_number_norm: str | None = None
    financial_year: str | None = None
    doc_date: date | None = None
    grand_total: Decimal | None = None
    created_at: datetime | None = None
    is_cancelled: bool = False


@dataclass(frozen=True)
class DuplicateCheckResult:
    """Outcome of duplicate evaluation for a single invoice or source file."""

    duplicate_status: (
        str  # UNIQUE | CONFIRMED_FILE_DUPLICATE | CONFIRMED_BUSINESS_DUPLICATE | POSSIBLE_DUPLICATE
    )
    duplicate_of_invoice_id: str | None = None
    duplicate_of_source_file_id: str | None = None
    reason: str | None = None
    similarity_score: float | None = None


def _utc_sort_key(dt: datetime | None, record_id: str) -> tuple[datetime, str]:
    if dt is None:
        return (datetime.min.replace(tzinfo=UTC), record_id)
    if dt.tzinfo is None:
        return (dt.replace(tzinfo=UTC), record_id)
    return (dt, record_id)


def _is_earlier(
    other_dt: datetime | None,
    other_id: str,
    target_dt: datetime | None,
    target_id: str,
) -> bool:
    if other_dt is None or target_dt is None:
        return True
    return _utc_sort_key(other_dt, other_id) < _utc_sort_key(target_dt, target_id)


def _alnum_skeleton(doc_num: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", doc_num.upper())


def _zero_stripped_skeleton(doc_num: str) -> str:
    return re.sub(r"\d+", lambda m: str(int(m.group(0))), doc_num.upper())


def _is_sequential_series(num_a: str, num_b: str) -> bool:
    """Detect distinct sequential invoice numbers (e.g. INV-001 vs INV-002, 006A vs 006B)."""
    # Trailing single alphabetic suffix e.g. APF/25-26/006A vs APF/25-26/006B
    if len(num_a) == len(num_b) and len(num_a) >= 2:
        pa, pb = num_a[:-1], num_b[:-1]
        if (
            _alnum_skeleton(pa) == _alnum_skeleton(pb)
            and num_a[-1].isalpha()
            and num_b[-1].isalpha()
        ):
            if num_a[-1] != num_b[-1]:
                return True

    # Trailing integer counter after matching prefix (ignoring separator differences / vs -)
    ma = re.match(r"^(.*?)(\d+)$", num_a)
    mb = re.match(r"^(.*?)(\d+)$", num_b)
    if ma and mb and _alnum_skeleton(ma.group(1)) == _alnum_skeleton(mb.group(1)):
        if ma.group(2) != mb.group(2):
            # Keep multi-digit transpositions (e.g. 1042 vs 1402) out of sequential exemption
            if not (sorted(ma.group(2)) == sorted(mb.group(2)) and len(set(ma.group(2))) >= 3):
                return True

    return False


def is_highly_similar_invoice_number(num_a: str | None, num_b: str | None) -> tuple[bool, float]:
    """Return (is_similar, score) for normalized invoice numbers while avoiding sequential FPs."""
    a = normalize_doc_number(num_a)
    b = normalize_doc_number(num_b)
    if not a or not b:
        return False, 0.0
    if a == b:
        return True, 1.0

    # Punctuation-stripped match (e.g. MFC/25-26/042 vs MFC-25-26-042)
    skel_a = _alnum_skeleton(a)
    skel_b = _alnum_skeleton(b)
    if skel_a and skel_a == skel_b:
        return True, 0.98

    # Leading-zero difference (e.g. INV/042 vs INV/0042)
    if _zero_stripped_skeleton(a) == _zero_stripped_skeleton(b):
        return True, 0.96

    # OCR confusable skeleton (0/O, 1/I/L) when numbers exist
    if any(ch.isdigit() for ch in skel_a) and any(ch.isdigit() for ch in skel_b):
        if skel_a.translate(_OCR_CONFUSABLES) == skel_b.translate(_OCR_CONFUSABLES):
            return True, 0.95

    if _is_sequential_series(a, b):
        return False, 0.0

    # Prefix with duplicate marker like INV-1042 vs INV-1042-DUP / INV-1042-R1
    if len(skel_a) >= 4 and len(skel_b) >= 4:
        shorter, longer = (skel_a, skel_b) if len(skel_a) <= len(skel_b) else (skel_b, skel_a)
        if longer.startswith(shorter) and len(longer) - len(shorter) <= 5:
            return True, 0.90

    ratio = SequenceMatcher(None, skel_a, skel_b).ratio()
    if ratio >= 0.88 and len(min(skel_a, skel_b, key=len)) >= 5:
        return True, round(ratio, 4)

    return False, round(ratio, 4)


def detect_file_duplicate(
    *,
    organization_id: str,
    source_file_id: str,
    sha256_checksum: str | None,
    created_at: datetime | None,
    workspace_files: Sequence[SourceFileCandidate],
) -> DuplicateCheckResult | None:
    """Detect CONFIRMED_FILE_DUPLICATE when sha256 matches an earlier non-rejected SourceFile."""
    if not sha256_checksum:
        return None
    target_hash = sha256_checksum.strip().lower()
    if not target_hash:
        return None

    matches: list[SourceFileCandidate] = []
    for f in workspace_files:
        if f.organization_id != organization_id:
            continue
        if f.source_file_id == source_file_id:
            continue
        if f.status.upper() in _REJECTED_FILE_STATUSES:
            continue
        if f.sha256_checksum.strip().lower() != target_hash:
            continue
        if _is_earlier(f.created_at, f.source_file_id, created_at, source_file_id):
            matches.append(f)

    if not matches:
        return None

    earliest = min(matches, key=lambda x: _utc_sort_key(x.created_at, x.source_file_id))
    return DuplicateCheckResult(
        duplicate_status="CONFIRMED_FILE_DUPLICATE",
        duplicate_of_invoice_id=earliest.invoice_id,
        duplicate_of_source_file_id=earliest.source_file_id,
        reason=(
            f"Exact file SHA-256 checksum matches earlier file '{earliest.source_file_id}' "
            "in this workspace."
        ),
        similarity_score=1.0,
    )


def detect_invoice_duplicate(
    candidate: DuplicateCheckCandidate,
    existing_candidates: Sequence[DuplicateCheckCandidate],
    workspace_files: Sequence[SourceFileCandidate] = (),
) -> DuplicateCheckResult:
    """Evaluate duplicate status for an invoice against earlier workspace invoices and files."""
    if candidate.file_status and candidate.file_status.upper() in _REJECTED_FILE_STATUSES:
        return DuplicateCheckResult(duplicate_status="UNIQUE")

    # 1. File SHA-256 match against SourceFiles
    if candidate.source_file_id and candidate.sha256_checksum:
        file_dup = detect_file_duplicate(
            organization_id=candidate.organization_id,
            source_file_id=candidate.source_file_id,
            sha256_checksum=candidate.sha256_checksum,
            created_at=candidate.created_at,
            workspace_files=workspace_files,
        )
        if file_dup is not None:
            return file_dup

    # Filter earlier distinct invoices in the same organization
    earlier_invoices = [
        other
        for other in existing_candidates
        if other.organization_id == candidate.organization_id
        and other.invoice_id != candidate.invoice_id
        and not other.is_cancelled
        and not (other.file_status and other.file_status.upper() in _REJECTED_FILE_STATUSES)
        and _is_earlier(
            other.created_at, other.invoice_id, candidate.created_at, candidate.invoice_id
        )
    ]
    earlier_invoices.sort(key=lambda x: _utc_sort_key(x.created_at, x.invoice_id))

    # Also check sha256 directly across existing_candidates if workspace_files wasn't passed
    if candidate.sha256_checksum:
        target_hash = candidate.sha256_checksum.strip().lower()
        for other in earlier_invoices:
            if other.file_status and other.file_status.upper() in _REJECTED_FILE_STATUSES:
                continue
            if other.sha256_checksum and other.sha256_checksum.strip().lower() == target_hash:
                return DuplicateCheckResult(
                    duplicate_status="CONFIRMED_FILE_DUPLICATE",
                    duplicate_of_invoice_id=other.invoice_id,
                    duplicate_of_source_file_id=other.source_file_id,
                    reason=(
                        f"Exact file SHA-256 checksum matches earlier invoice "
                        f"'{other.doc_number_norm or other.invoice_id}'."
                    ),
                    similarity_score=1.0,
                )

    if candidate.is_cancelled:
        return DuplicateCheckResult(duplicate_status="UNIQUE")

    cand_doc_num = normalize_doc_number(candidate.doc_number_norm)
    cand_doc_type = (candidate.doc_type or "INVOICE").upper()
    cand_fy = (candidate.financial_year or "").strip() or None

    # 2. CONFIRMED_BUSINESS_DUPLICATE: exact (supplier, doc_type, doc_number_norm, fy)
    if candidate.supplier_id and cand_doc_num and cand_fy:
        for other in earlier_invoices:
            if other.supplier_id != candidate.supplier_id:
                continue
            if (other.doc_type or "INVOICE").upper() != cand_doc_type:
                continue
            if normalize_doc_number(other.doc_number_norm) != cand_doc_num:
                continue
            other_fy = (other.financial_year or "").strip() or None
            if other_fy and other_fy == cand_fy:
                return DuplicateCheckResult(
                    duplicate_status="CONFIRMED_BUSINESS_DUPLICATE",
                    duplicate_of_invoice_id=other.invoice_id,
                    duplicate_of_source_file_id=other.source_file_id,
                    reason=(
                        f"Confirmed business duplicate: supplier already billed document "
                        f"'{cand_doc_num}' for FY {cand_fy}."
                    ),
                    similarity_score=1.0,
                )

    # 3. POSSIBLE_DUPLICATE: STRICTLY same supplier_id (never across different suppliers!)
    if not candidate.supplier_id:
        return DuplicateCheckResult(duplicate_status="UNIQUE")

    best_possible: DuplicateCheckResult | None = None
    best_score = 0.0

    for other in earlier_invoices:
        if other.supplier_id != candidate.supplier_id:
            continue
        if (other.doc_type or "INVOICE").upper() != cand_doc_type:
            continue

        # 3a. Same amount (> 0) + close date within 7 days
        if (
            candidate.grand_total is not None
            and other.grand_total is not None
            and candidate.grand_total > Decimal("0")
            and candidate.grand_total == other.grand_total
            and candidate.doc_date is not None
            and other.doc_date is not None
            and abs((candidate.doc_date - other.doc_date).days) <= 7
        ):
            days_apart = abs((candidate.doc_date - other.doc_date).days)
            return DuplicateCheckResult(
                duplicate_status="POSSIBLE_DUPLICATE",
                duplicate_of_invoice_id=other.invoice_id,
                duplicate_of_source_file_id=other.source_file_id,
                reason=(
                    f"Possible duplicate: same supplier billed identical amount "
                    f"{candidate.grand_total} within {days_apart} "
                    f"day(s) of document '{other.doc_number_norm or other.invoice_id}'."
                ),
                similarity_score=0.92,
            )

        # 3b. Highly similar invoice number within same or unknown FY
        other_fy = (other.financial_year or "").strip() or None
        if cand_fy and other_fy and cand_fy != other_fy:
            continue

        similar, score = is_highly_similar_invoice_number(cand_doc_num, other.doc_number_norm)
        if similar and score > best_score:
            best_score = score
            best_possible = DuplicateCheckResult(
                duplicate_status="POSSIBLE_DUPLICATE",
                duplicate_of_invoice_id=other.invoice_id,
                duplicate_of_source_file_id=other.source_file_id,
                reason=(
                    f"Possible duplicate: invoice number '{cand_doc_num}' is highly similar to "
                    f"earlier invoice '{other.doc_number_norm}' from the same supplier."
                ),
                similarity_score=score,
            )

    if best_possible is not None:
        return best_possible

    return DuplicateCheckResult(duplicate_status="UNIQUE")


def detect_duplicates_for_workspace(
    candidates: Sequence[DuplicateCheckCandidate],
    workspace_files: Sequence[SourceFileCandidate] = (),
) -> dict[str, DuplicateCheckResult]:
    """Evaluate duplicate status across all invoices in a workspace deterministically."""
    ordered = sorted(
        candidates,
        key=lambda c: _utc_sort_key(c.created_at, c.invoice_id),
    )
    results: dict[str, DuplicateCheckResult] = {}
    seen_canonical: list[DuplicateCheckCandidate] = []

    for cand in ordered:
        res = detect_invoice_duplicate(cand, seen_canonical, workspace_files=workspace_files)
        results[cand.invoice_id] = res
        # Keep earliest instances available; point chained duplicates to earliest match
        seen_canonical.append(cand)

    return results


def check_workspace_duplicates(
    db: Session,
    organization_id: str,
    target_invoice_ids: Sequence[str] | None = None,
) -> dict[str, DuplicateCheckResult]:
    """Load workspace invoices and source files from DB and evaluate duplicates per tenant."""
    sf_rows = db.scalars(
        select(SourceFile).where(SourceFile.organization_id == organization_id)
    ).all()
    sf_by_id = {sf.id: sf for sf in sf_rows}

    inv_rows = db.execute(
        select(Invoice, DocumentHeader)
        .join(DocumentHeader, Invoice.source_header_id == DocumentHeader.id)
        .where(
            Invoice.organization_id == organization_id,
            DocumentHeader.organization_id == organization_id,
        )
    ).all()

    invoice_by_sf_id: dict[str, str] = {}
    candidates: list[DuplicateCheckCandidate] = []
    for inv, hdr in inv_rows:
        sf = sf_by_id.get(hdr.source_file_id)
        invoice_by_sf_id[hdr.source_file_id] = inv.id
        candidates.append(
            DuplicateCheckCandidate(
                invoice_id=inv.id,
                organization_id=inv.organization_id,
                source_file_id=hdr.source_file_id,
                sha256_checksum=sf.sha256_checksum if sf else None,
                file_status=sf.status if sf else None,
                supplier_id=inv.supplier_id,
                doc_type=hdr.doc_type,
                doc_number_norm=inv.invoice_number_norm or hdr.doc_number_norm,
                financial_year=inv.financial_year or hdr.financial_year,
                doc_date=hdr.doc_date,
                grand_total=hdr.grand_total,
                created_at=inv.created_at,
                is_cancelled=hdr.is_cancelled,
            )
        )

    workspace_files = [
        SourceFileCandidate(
            source_file_id=sf.id,
            organization_id=sf.organization_id,
            sha256_checksum=sf.sha256_checksum,
            status=sf.status,
            created_at=sf.created_at,
            invoice_id=invoice_by_sf_id.get(sf.id),
        )
        for sf in sf_rows
    ]

    all_results = detect_duplicates_for_workspace(candidates, workspace_files=workspace_files)
    if target_invoice_ids is None:
        return all_results
    target_set = set(target_invoice_ids)
    return {inv_id: res for inv_id, res in all_results.items() if inv_id in target_set}

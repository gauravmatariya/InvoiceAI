"""Pure deterministic DB-independent three-way matching core using Decimal arithmetic."""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import (
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
    Decimal,
)
from typing import Any

from backend.app.engine.normalizer import (
    are_attributes_compatible,
    extract_sku_attributes,
    normalize_doc_number,
    normalize_gstin,
    normalize_sku,
    normalize_supplier_name,
    normalize_unit,
    validate_gstin,
)

try:
    from backend.app.extraction.sku_ranker import (
        rank_sku_candidates as _external_rank_sku_candidates,
    )
except Exception:
    _external_rank_sku_candidates = None  # type: ignore[assignment]

_ROUNDING_MODES: dict[str, str] = {
    "HALF_UP": ROUND_HALF_UP,
    "HALF_EVEN": ROUND_HALF_EVEN,
    "DOWN": ROUND_DOWN,
    "UP": ROUND_UP,
    "CEILING": ROUND_CEILING,
    "FLOOR": ROUND_FLOOR,
}

_REASON_PRIORITY: list[str] = [
    "CONFIRMED_DUPLICATE",
    "CANCELLED_DOCUMENT",
    "UNSUPPORTED_DOC_TYPE",
    "SUPPLIER_MISMATCH",
    "SUPPLIER_CONFLICT",
    "MISSING_PO",
    "AMBIGUOUS_PO",
    "CURRENCY_MISMATCH",
    "MISSING_REQUIRED_AMOUNT",
    "MISSING_LINE_AMOUNT",
    "MISSING_LINE_ITEMS",
    "INVALID_LINE_VALUE",
    "UNIT_AMBIGUITY",
    "UNMATCHED_SKU",
    "MISSING_RECEIPT",
    "OVER_BILLED_CAPACITY",
    "PARTIAL_DELIVERY",
    "PRICE_MISMATCH",
    "TAX_MISMATCH",
    "TOTAL_MISMATCH",
    "WEAK_OCR",
    "DATE_AMBIGUOUS",
    "POSSIBLE_DUPLICATE",
]

_CURRENCY_SYMBOLS: dict[str, str] = {
    "INR": "₹",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
}


@dataclass(frozen=True)
class PolicyInput:
    """Immutable tolerance and clearance policy snapshot."""

    policy_id: str = "default"
    version: int = 1
    qty_tolerance_pct: Decimal = Decimal("0")
    price_tolerance_pct: Decimal = Decimal("0")
    amount_rounding_tolerance: Decimal = Decimal("0")
    rounding_mode: str = "HALF_UP"
    require_po_for_clearance: bool = True
    require_grn_for_clearance: bool = True
    base_currency: str = "INR"


@dataclass(frozen=True)
class POLineInput:
    """Pure input representation of a PurchaseOrderLine."""

    po_line_id: str
    purchase_order_id: str
    line_number: int
    sku_norm: str
    ordered_qty: Decimal
    expected_rate: Decimal
    unit_norm: str = "PCS"
    description: str = ""
    tax_rate: Decimal | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    source: dict[str, Any] | None = None


@dataclass(frozen=True)
class POInput:
    """Pure input representation of a PurchaseOrder."""

    purchase_order_id: str
    po_number_raw: str
    po_number_norm: str
    supplier_id: str | None = None
    supplier_name: str | None = None
    supplier_gstin: str | None = None
    currency: str = "INR"
    status: str = "OPEN"
    financial_year: str | None = None
    lines: list[POLineInput] = field(default_factory=list)
    source: dict[str, Any] | None = None


@dataclass(frozen=True)
class ReceiptInput:
    """Pure input representation of a GRN ReceiptEvent."""

    receipt_id: str
    purchase_order_id: str | None
    purchase_order_line_id: str | None = None
    supplier_id: str | None = None
    grn_number_norm: str = ""
    sku_norm: str | None = None
    event_type: str = "ACCEPTED"  # ACCEPTED | RETURNED | REJECTED
    quantity: Decimal = Decimal("0")
    unit_norm: str = "PCS"
    event_date: date | None = None
    source: dict[str, Any] | None = None


@dataclass(frozen=True)
class AliasInput:
    """Pure input representation of a VendorAlias."""

    alias_id: str
    supplier_id: str
    alias_sku_norm: str
    canonical_sku_norm: str
    source_unit: str = "PCS"
    target_unit: str = "PCS"
    pack_conversion: Decimal = Decimal("1")
    status: str = "APPROVED"
    alias_description: str | None = None


@dataclass(frozen=True)
class PriorAllocationInput:
    """Previously confirmed allocation against a PO line by another invoice."""

    invoice_id: str
    invoice_line_id: str
    purchase_order_line_id: str
    allocated_qty: Decimal
    is_active: bool = True


@dataclass(frozen=True)
class InvoiceLineInput:
    """Pure input representation of an invoice DocumentLine."""

    invoice_line_id: str
    line_number: int
    sku_raw: str | None = None
    sku_norm: str | None = None
    description_raw: str | None = None
    quantity: Decimal | None = None
    unit_raw: str | None = None
    unit_norm: str | None = None
    unit_price: Decimal | None = None
    discount_amount: Decimal | None = None
    tax_amount: Decimal | None = None
    line_total: Decimal | None = None
    needs_confirmation: bool = False
    confidence: Decimal | None = None
    source: dict[str, Any] | None = None


@dataclass(frozen=True)
class InvoiceInput:
    """Pure input representation of an Invoice and its DocumentHeader."""

    invoice_id: str
    organization_id: str
    batch_id: str | None = None
    doc_type: str = "INVOICE"  # INVOICE | CREDIT_NOTE | RETURN | CANCELLED
    supplier_id: str | None = None
    supplier_name: str | None = None
    supplier_gstin: str | None = None
    invoice_number_raw: str | None = None
    invoice_number_norm: str | None = None
    po_reference_raw: str | None = None
    po_reference_norm: str | None = None
    financial_year: str | None = None
    doc_date: date | None = None
    doc_date_raw: str | None = None
    date_ambiguous: bool = False
    currency: str = "INR"
    subtotal: Decimal | None = None
    discount_amount: Decimal | None = None
    cgst_amount: Decimal | None = None
    sgst_amount: Decimal | None = None
    igst_amount: Decimal | None = None
    other_charges: Decimal | None = None
    stated_tax_total: Decimal | None = None
    grand_total: Decimal | None = None
    is_cancelled: bool = False
    weak_ocr: bool = False
    supplier_conflict: bool = False
    supplier_conflict_reason: str | None = None
    duplicate_status: str = "UNIQUE"
    duplicate_of_invoice_id: str | None = None
    lines: list[InvoiceLineInput] = field(default_factory=list)
    source: dict[str, Any] | None = None


@dataclass
class MatchLineOutput:
    """Deterministic per-line reconciliation outcome."""

    invoice_line_id: str
    line_number: int
    sku_raw: str | None = None
    sku_norm: str | None = None
    description_raw: str | None = None
    unit_raw: str | None = None
    unit_norm: str | None = None
    matched_po_line_id: str | None = None
    matched_po_sku: str | None = None
    matched_via: str = "unmatched"
    alias_label: str | None = None
    ordered_qty: Decimal | None = None
    accepted_qty: Decimal | None = None
    previously_billed_qty: Decimal | None = None
    current_billed_qty: Decimal | None = None
    available_qty: Decimal | None = None
    supported_qty: Decimal | None = None
    unsupported_qty: Decimal | None = None
    expected_rate: Decimal | None = None
    actual_rate: Decimal | None = None
    tax_amount: Decimal | None = None
    qty_exposure: Decimal = Decimal("0.00")
    rate_exposure: Decimal = Decimal("0.00")
    favourable_rate_diff: Decimal = Decimal("0.00")
    line_known_exposure: Decimal = Decimal("0.00")
    exposure_unknown: bool = False
    unknown_reason: str | None = None
    reason_codes: list[str] = field(default_factory=list)
    explanation: str = ""
    suggested_next_step: str = ""
    invoice_source: dict[str, Any] | None = None
    po_source: dict[str, Any] | None = None
    grn_sources: list[dict[str, Any]] = field(default_factory=list)
    sku_candidates: list[dict[str, Any]] = field(default_factory=list)

    def to_schema_dict(self) -> dict[str, Any]:
        """Serialize into ReconciledLineResult-compatible JSON dictionary."""
        return {
            "invoice_line_id": self.invoice_line_id,
            "line_number": self.line_number,
            "sku_raw": self.sku_raw,
            "sku_norm": self.sku_norm,
            "description_raw": self.description_raw,
            "unit_raw": self.unit_raw,
            "unit_norm": self.unit_norm,
            "matched_po_line_id": self.matched_po_line_id,
            "matched_po_sku": self.matched_po_sku,
            "matched_via": self.matched_via,
            "alias_label": self.alias_label,
            "ordered_qty": _dec_to_str(self.ordered_qty),
            "accepted_qty": _dec_to_str(self.accepted_qty),
            "previously_billed_qty": _dec_to_str(self.previously_billed_qty),
            "current_billed_qty": _dec_to_str(self.current_billed_qty),
            "available_qty": _dec_to_str(self.available_qty),
            "supported_qty": _dec_to_str(self.supported_qty),
            "unsupported_qty": _dec_to_str(self.unsupported_qty),
            "expected_rate": _dec_to_str(self.expected_rate),
            "actual_rate": _dec_to_str(self.actual_rate),
            "tax_amount": _dec_to_str(self.tax_amount),
            "qty_exposure": _dec_to_str(self.qty_exposure) or "0.00",
            "rate_exposure": _dec_to_str(self.rate_exposure) or "0.00",
            "favourable_rate_diff": _dec_to_str(self.favourable_rate_diff) or "0.00",
            "line_known_exposure": _dec_to_str(self.line_known_exposure) or "0.00",
            "exposure_unknown": self.exposure_unknown,
            "unknown_reason": self.unknown_reason,
            "reason_codes": list(self.reason_codes),
            "explanation": self.explanation,
            "suggested_next_step": self.suggested_next_step,
            "invoice_source": self.invoice_source,
            "po_source": self.po_source,
            "grn_sources": list(self.grn_sources),
            "sku_candidates": list(self.sku_candidates),
        }


@dataclass
class MatchInvoiceOutput:
    """Deterministic invoice-level reconciliation output."""

    invoice_id: str
    matched_po_id: str | None = None
    status: str = "NEEDS_REVIEW"  # MATCHED | NEEDS_REVIEW | DUPLICATE
    severity: str = "NONE"  # NONE | LOW | MEDIUM | HIGH | CRITICAL
    primary_reason_code: str = "MATCHED"
    reason_codes: list[str] = field(default_factory=list)
    billed_amount: Decimal | None = None
    known_exposure_amount: Decimal = Decimal("0.00")
    favourable_variance_amount: Decimal = Decimal("0.00")
    exposure_unknown: bool = False
    unknown_reasons: list[str] = field(default_factory=list)
    unexplained_total_diff: Decimal | None = None
    tax_diff: Decimal | None = None
    summary_explanation: str = ""
    suggested_next_step: str = ""
    line_results: list[MatchLineOutput] = field(default_factory=list)
    allocations_to_create: list[tuple[str, str, Decimal, str]] = field(default_factory=list)


@dataclass
class _POLineReceiptSummary:
    accepted_raw: Decimal = Decimal("0")
    returned_raw: Decimal = Decimal("0")
    rejected_raw: Decimal = Decimal("0")
    net_accepted: Decimal = Decimal("0")
    has_events: bool = False
    unit_ambiguous: bool = False
    grn_sources: list[dict[str, Any]] = field(default_factory=list)


def _dec_to_str(val: Decimal | None) -> str | None:
    if val is None:
        return None
    normalized = format(val, "f")
    if "." in normalized:
        whole, frac = normalized.split(".", 1)
        frac = frac.rstrip("0")
        if len(frac) < 2:
            frac = frac.ljust(2, "0")
        return f"{whole}.{frac}"
    return f"{normalized}.00"


def _quantize_money(val: Decimal, rounding_mode: str = "HALF_UP") -> Decimal:
    rm = _ROUNDING_MODES.get(rounding_mode.upper(), ROUND_HALF_UP)
    return val.quantize(Decimal("0.01"), rounding=rm)


def _fmt_num(val: Decimal) -> str:
    text = format(val.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _fmt_money(val: Decimal, currency: str) -> str:
    sym = _CURRENCY_SYMBOLS.get(currency.upper(), f"{currency.upper()} ")
    q = _quantize_money(val)
    if q == q.to_integral_value():
        return f"{sym}{int(q)}"
    return f"{sym}{format(q, 'f')}"


def _ordered_reasons(reasons: set[str]) -> list[str]:
    priority_index = {code: idx for idx, code in enumerate(_REASON_PRIORITY)}
    return sorted(reasons, key=lambda c: (priority_index.get(c, 999), c))


def _compute_severity(reason_codes: list[str], known_exposure: Decimal) -> str:
    if not reason_codes:
        return "NONE"
    code_set = set(reason_codes)
    if "SUPPLIER_MISMATCH" in code_set:
        return "CRITICAL"
    if code_set & {
        "CONFIRMED_DUPLICATE",
        "MISSING_PO",
        "AMBIGUOUS_PO",
        "CURRENCY_MISMATCH",
        "UNIT_AMBIGUITY",
        "MISSING_RECEIPT",
        "OVER_BILLED_CAPACITY",
        "MISSING_REQUIRED_AMOUNT",
        "MISSING_LINE_AMOUNT",
        "SUPPLIER_CONFLICT",
    }:
        return "HIGH"
    if known_exposure >= Decimal("10000.00"):
        return "HIGH"
    if code_set & {
        "PARTIAL_DELIVERY",
        "PRICE_MISMATCH",
        "TAX_MISMATCH",
        "TOTAL_MISMATCH",
        "UNMATCHED_SKU",
        "WEAK_OCR",
        "POSSIBLE_DUPLICATE",
        "UNSUPPORTED_DOC_TYPE",
    }:
        return "MEDIUM"
    return "LOW"


def _po_matches_supplier(po: POInput, invoice: InvoiceInput) -> bool:
    if invoice.supplier_id and po.supplier_id:
        if invoice.supplier_id != po.supplier_id:
            return False
    elif invoice.supplier_id or po.supplier_id:
        # One side resolved supplier_id and the other didn't; verify GSTIN / name strictly.
        inv_gstin = normalize_gstin(invoice.supplier_gstin)
        po_gstin = normalize_gstin(po.supplier_gstin)
        if inv_gstin and po_gstin and validate_gstin(inv_gstin) and validate_gstin(po_gstin):
            if inv_gstin != po_gstin:
                return False
        else:
            inv_name = normalize_supplier_name(invoice.supplier_name)
            po_name = normalize_supplier_name(po.supplier_name)
            if not inv_name or not po_name or inv_name != po_name:
                return False

    inv_gstin = normalize_gstin(invoice.supplier_gstin)
    po_gstin = normalize_gstin(po.supplier_gstin)
    if inv_gstin and po_gstin and validate_gstin(inv_gstin) and validate_gstin(po_gstin):
        if inv_gstin != po_gstin:
            return False

    inv_name = normalize_supplier_name(invoice.supplier_name)
    po_name = normalize_supplier_name(po.supplier_name)
    if inv_name and po_name and inv_name != po_name:
        # Same supplier_id with different display names: require meaningful word overlap
        inv_tokens = {t for t in inv_name.split() if t not in {"PVT", "LTD", "LLP", "CO", "INC"}}
        po_tokens = {t for t in po_name.split() if t not in {"PVT", "LTD", "LLP", "CO", "INC"}}
        if inv_tokens and po_tokens and not (inv_tokens & po_tokens):
            return False

    return True


def _find_unit_conversion(
    *,
    supplier_id: str | None,
    sku_norm: str,
    from_unit: str,
    to_unit: str,
    aliases: Sequence[AliasInput],
) -> tuple[Decimal | None, AliasInput | None]:
    f_unit = normalize_unit(from_unit)
    t_unit = normalize_unit(to_unit)
    if not f_unit or not t_unit:
        return None, None
    if f_unit == t_unit:
        return Decimal("1"), None

    for alias in aliases:
        if alias.status.upper() != "APPROVED":
            continue
        if supplier_id and alias.supplier_id != supplier_id:
            continue
        alias_src_sku = normalize_sku(alias.alias_sku_norm)
        alias_tgt_sku = normalize_sku(alias.canonical_sku_norm)
        if sku_norm not in (alias_src_sku, alias_tgt_sku):
            continue
        if (
            normalize_unit(alias.source_unit) == f_unit
            and normalize_unit(alias.target_unit) == t_unit
        ):
            if alias.pack_conversion > Decimal("0"):
                return alias.pack_conversion, alias

    return None, None


def _char_ngrams(text: str, n_min: int = 3, n_max: int = 5) -> set[str]:
    cleaned = f" {text.upper()} "
    grams: set[str] = set()
    for n in range(n_min, n_max + 1):
        if len(cleaned) >= n:
            for i in range(len(cleaned) - n + 1):
                grams.add(cleaned[i : i + n])
    return grams


def _suggest_sku_candidates(
    inv_line: InvoiceLineInput,
    po_lines: Sequence[POLineInput],
    top_k: int = 3,
) -> list[dict[str, Any]]:
    if not po_lines:
        return []

    if _external_rank_sku_candidates is not None:
        try:
            sig = inspect.signature(_external_rank_sku_candidates)
            kwargs: dict[str, Any] = {}
            params = sig.parameters
            query_text = " ".join(
                p for p in (inv_line.sku_raw or inv_line.sku_norm, inv_line.description_raw) if p
            )
            po_line_dicts = [
                {
                    "id": pl.po_line_id,
                    "purchase_order_line_id": pl.po_line_id,
                    "sku_norm": pl.sku_norm,
                    "description": pl.description,
                    "unit_norm": pl.unit_norm,
                    "attributes_json": pl.attributes,
                }
                for pl in po_lines
            ]
            if "query" in params:
                kwargs["query"] = query_text
            if "query_sku" in params:
                kwargs["query_sku"] = inv_line.sku_norm or inv_line.sku_raw or ""
            if "query_desc" in params:
                kwargs["query_desc"] = inv_line.description_raw or ""
            if "query_description" in params:
                kwargs["query_description"] = inv_line.description_raw or ""
            if "query_unit" in params:
                kwargs["query_unit"] = normalize_unit(inv_line.unit_norm or inv_line.unit_raw)
            if "candidates" in params:
                kwargs["candidates"] = po_line_dicts
            if "po_lines" in params:
                kwargs["po_lines"] = po_line_dicts
            if "top_k" in params:
                kwargs["top_k"] = top_k
            ext_results = _external_rank_sku_candidates(**kwargs)
            normalized_ext: list[dict[str, Any]] = []
            for item in ext_results or []:
                if isinstance(item, dict):
                    normalized_ext.append(item)
                elif hasattr(item, "model_dump"):
                    normalized_ext.append(item.model_dump())
            if normalized_ext:
                return normalized_ext[:top_k]
        except Exception:
            pass

    # Deterministic standalone char n-gram + attribute-compatibility scorer
    inv_text = " ".join(
        p
        for p in (inv_line.sku_raw or inv_line.sku_norm or "", inv_line.description_raw or "")
        if p
    ).strip()
    if not inv_text:
        return []
    inv_grams = _char_ngrams(inv_text)
    inv_attrs = extract_sku_attributes(inv_text)
    inv_unit = normalize_unit(inv_line.unit_norm or inv_line.unit_raw)

    scored: list[dict[str, Any]] = []
    for pl in po_lines:
        po_text = f"{pl.sku_norm} {pl.description}".strip()
        po_grams = _char_ngrams(po_text)
        union = inv_grams | po_grams
        jaccard = (len(inv_grams & po_grams) / len(union)) if union else 0.0
        po_attrs = pl.attributes or extract_sku_attributes(po_text)
        compat, conflicts = are_attributes_compatible(inv_attrs, po_attrs)
        evidence: list[str] = []
        if not compat:
            jaccard *= 0.35
            evidence.extend(conflicts)
        if inv_unit and pl.unit_norm and inv_unit != normalize_unit(pl.unit_norm):
            jaccard *= 0.75
            evidence.append(f"unit_diff:{inv_unit}!={normalize_unit(pl.unit_norm)}")
        if compat:
            evidence.append("attributes_compatible")

        scored.append(
            {
                "purchase_order_line_id": pl.po_line_id,
                "sku_norm": pl.sku_norm,
                "description": pl.description,
                "score": round(jaccard, 4),
                "method": "tfidf_char_ngram",
                "evidence": evidence,
                "attribute_compatible": compat,
            }
        )

    scored.sort(key=lambda item: (-item["score"], item["sku_norm"]))
    return scored[:top_k]


def _aggregate_po_receipts(
    *,
    matched_po: POInput,
    receipts: Sequence[ReceiptInput],
    aliases: Sequence[AliasInput],
    supplier_id: str | None,
) -> dict[str, _POLineReceiptSummary]:
    summaries: dict[str, _POLineReceiptSummary] = {
        pl.po_line_id: _POLineReceiptSummary() for pl in matched_po.lines
    }

    po_lines_by_id = {pl.po_line_id: pl for pl in matched_po.lines}
    po_lines_sorted = sorted(matched_po.lines, key=lambda pl: pl.line_number)

    def _add_to_line(
        pl: POLineInput, event_type: str, qty: Decimal, unit: str, source: dict[str, Any] | None
    ) -> None:
        summary = summaries[pl.po_line_id]
        summary.has_events = True
        if source and source not in summary.grn_sources:
            summary.grn_sources.append(source)

        r_unit = normalize_unit(unit or pl.unit_norm)
        pl_unit = normalize_unit(pl.unit_norm)
        conv, _ = _find_unit_conversion(
            supplier_id=supplier_id,
            sku_norm=normalize_sku(pl.sku_norm),
            from_unit=r_unit,
            to_unit=pl_unit,
            aliases=aliases,
        )
        if conv is None:
            summary.unit_ambiguous = True
            return

        converted_qty = qty * conv
        etype = (event_type or "ACCEPTED").upper()
        if etype == "ACCEPTED":
            summary.accepted_raw += converted_qty
        elif etype == "RETURNED":
            summary.returned_raw += converted_qty
        elif etype == "REJECTED":
            summary.rejected_raw += converted_qty

    po_level_receipts: list[ReceiptInput] = []
    for r in receipts:
        if r.purchase_order_line_id and r.purchase_order_line_id in po_lines_by_id:
            _add_to_line(
                po_lines_by_id[r.purchase_order_line_id],
                r.event_type,
                r.quantity,
                r.unit_norm,
                r.source,
            )
        elif (
            r.purchase_order_line_id is None and r.purchase_order_id == matched_po.purchase_order_id
        ):
            po_level_receipts.append(r)

    # Distribute PO-level receipts without double counting across split PO lines
    for r in po_level_receipts:
        r_sku = normalize_sku(r.sku_norm)
        matching_lines: list[POLineInput] = []
        for pl in po_lines_sorted:
            pl_sku = normalize_sku(pl.sku_norm)
            if not r_sku or r_sku == pl_sku:
                matching_lines.append(pl)
                continue
            # Also match approved alias SKUs on GRN
            for alias in aliases:
                if (
                    alias.status.upper() == "APPROVED"
                    and (not supplier_id or alias.supplier_id == supplier_id)
                    and normalize_sku(alias.alias_sku_norm) == r_sku
                    and normalize_sku(alias.canonical_sku_norm) == pl_sku
                ):
                    matching_lines.append(pl)
                    break

        if not matching_lines:
            continue
        if len(matching_lines) == 1:
            _add_to_line(matching_lines[0], r.event_type, r.quantity, r.unit_norm, r.source)
            continue

        etype = (r.event_type or "ACCEPTED").upper()
        if etype == "ACCEPTED":
            remaining = r.quantity
            for idx, pl in enumerate(matching_lines):
                if remaining <= Decimal("0"):
                    break
                if idx == len(matching_lines) - 1:
                    alloc = remaining
                else:
                    room = max(Decimal("0"), pl.ordered_qty - summaries[pl.po_line_id].accepted_raw)
                    alloc = min(remaining, room)
                if alloc > Decimal("0"):
                    _add_to_line(pl, etype, alloc, r.unit_norm, r.source)
                    remaining -= alloc
            if remaining > Decimal("0"):
                _add_to_line(matching_lines[-1], etype, remaining, r.unit_norm, r.source)
        elif etype == "RETURNED":
            remaining = r.quantity
            for idx, pl in enumerate(reversed(matching_lines)):
                if remaining <= Decimal("0"):
                    break
                if idx == len(matching_lines) - 1:
                    alloc = remaining
                else:
                    avail_acc = max(
                        Decimal("0"),
                        summaries[pl.po_line_id].accepted_raw
                        - summaries[pl.po_line_id].returned_raw,
                    )
                    alloc = min(remaining, avail_acc)
                if alloc > Decimal("0"):
                    _add_to_line(pl, etype, alloc, r.unit_norm, r.source)
                    remaining -= alloc
        else:
            _add_to_line(matching_lines[0], etype, r.quantity, r.unit_norm, r.source)

    for summary in summaries.values():
        summary.net_accepted = max(Decimal("0"), summary.accepted_raw - summary.returned_raw)

    return summaries


def _resolve_po_lines_for_invoice_line(
    *,
    inv_line: InvoiceLineInput,
    matched_po: POInput,
    aliases: Sequence[AliasInput],
    supplier_id: str | None,
) -> tuple[str, str | None, list[tuple[POLineInput, Decimal]], bool, str | None]:
    """Resolve matching PO lines and unit conversion factors for an invoice line.

    Returns:
        (matched_via, alias_label, [(po_line, conversion_factor)], unit_ambiguous, unit_reason)
    """
    inv_sku = normalize_sku(inv_line.sku_norm or inv_line.sku_raw)
    inv_unit = normalize_unit(inv_line.unit_norm or inv_line.unit_raw)
    po_lines = sorted(matched_po.lines, key=lambda p: p.line_number)

    if not inv_sku:
        return "unmatched", None, [], False, None

    # 1. Exact SKU match
    exact_pls = [pl for pl in po_lines if normalize_sku(pl.sku_norm) == inv_sku]
    if exact_pls:
        compatible: list[tuple[POLineInput, Decimal]] = []
        alias_label: str | None = None
        for pl in exact_pls:
            pl_unit = normalize_unit(pl.unit_norm)
            if not inv_unit or inv_unit == pl_unit:
                compatible.append((pl, Decimal("1")))
            else:
                conv, used_alias = _find_unit_conversion(
                    supplier_id=supplier_id,
                    sku_norm=inv_sku,
                    from_unit=inv_unit,
                    to_unit=pl_unit,
                    aliases=aliases,
                )
                if conv is not None:
                    compatible.append((pl, conv))
                    if used_alias is not None:
                        alias_label = (
                            f"{used_alias.source_unit}->{used_alias.target_unit} "
                            f"(x{_fmt_num(conv)})"
                        )
        if compatible:
            return "exact_sku", alias_label, compatible, False, None

        po_units = ", ".join(sorted({normalize_unit(pl.unit_norm) for pl in exact_pls}))
        return (
            "exact_sku",
            None,
            [(exact_pls[0], Decimal("1"))],
            True,
            (
                f"Invoice bills in {inv_unit}, whereas PO specifies {po_units} "
                "with no approved pack conversion."
            ),
        )

    # 2. Approved VendorAlias lookup
    matching_aliases = [
        a
        for a in aliases
        if a.status.upper() == "APPROVED"
        and (not supplier_id or a.supplier_id == supplier_id)
        and normalize_sku(a.alias_sku_norm) == inv_sku
    ]
    if matching_aliases:
        # Prefer aliases whose source_unit matches inv_unit
        matching_aliases.sort(
            key=lambda a: (
                0 if normalize_unit(a.source_unit) == inv_unit else 1,
                a.alias_id,
            )
        )
        canonical_targets = {normalize_sku(a.canonical_sku_norm) for a in matching_aliases}
        alias_pls = [pl for pl in po_lines if normalize_sku(pl.sku_norm) in canonical_targets]
        if alias_pls:
            compatible_alias: list[tuple[POLineInput, Decimal]] = []
            chosen_label: str | None = None
            for pl in alias_pls:
                pl_unit = normalize_unit(pl.unit_norm)
                pl_sku = normalize_sku(pl.sku_norm)
                for a in matching_aliases:
                    if normalize_sku(a.canonical_sku_norm) != pl_sku:
                        continue
                    src_u = normalize_unit(a.source_unit)
                    tgt_u = normalize_unit(a.target_unit)
                    if not inv_unit or (
                        inv_unit == pl_unit and (src_u == inv_unit or tgt_u == inv_unit)
                    ):
                        conv = (
                            a.pack_conversion
                            if src_u != tgt_u and a.pack_conversion > Decimal("0")
                            else Decimal("1")
                        )
                        compatible_alias.append((pl, conv))
                        chosen_label = f"{a.alias_sku_norm} -> {a.canonical_sku_norm}"
                        break
                    if src_u == inv_unit and tgt_u == pl_unit and a.pack_conversion > Decimal("0"):
                        compatible_alias.append((pl, a.pack_conversion))
                        chosen_label = (
                            f"{a.alias_sku_norm} -> {a.canonical_sku_norm} "
                            f"({src_u}->{tgt_u} x{_fmt_num(a.pack_conversion)})"
                        )
                        break

            if compatible_alias:
                return "approved_alias", chosen_label, compatible_alias, False, None

            po_units = ", ".join(sorted({normalize_unit(pl.unit_norm) for pl in alias_pls}))
            return (
                "approved_alias",
                f"{matching_aliases[0].alias_sku_norm} -> {matching_aliases[0].canonical_sku_norm}",
                [(alias_pls[0], Decimal("1"))],
                True,
                (
                    f"Matched alias SKU to PO, but invoice unit {inv_unit} differs from "
                    f"PO unit {po_units} without an approved unit conversion."
                ),
            )

    return "unmatched", None, [], False, None


def _check_tax_and_totals(
    *,
    invoice: InvoiceInput,
    policy: PolicyInput,
) -> tuple[list[str], Decimal | None, Decimal | None]:
    """Verify CGST+SGST+IGST vs stated_tax_total and header grand_total arithmetic."""
    reasons: list[str] = []
    tol = policy.amount_rounding_tolerance
    tax_diff: Decimal | None = None
    unexplained_total_diff: Decimal | None = None

    has_tax_components = any(
        x is not None for x in (invoice.cgst_amount, invoice.sgst_amount, invoice.igst_amount)
    )
    tax_components_sum = (
        (invoice.cgst_amount or Decimal("0"))
        + (invoice.sgst_amount or Decimal("0"))
        + (invoice.igst_amount or Decimal("0"))
    )

    if invoice.stated_tax_total is not None and has_tax_components:
        tax_diff = invoice.stated_tax_total - tax_components_sum
        if abs(tax_diff) > tol:
            reasons.append("TAX_MISMATCH")

    # Line-level tax sum check when line taxes are present
    line_taxes = [ln.tax_amount for ln in invoice.lines if ln.tax_amount is not None]
    if invoice.stated_tax_total is not None and line_taxes:
        line_tax_sum = sum(line_taxes, Decimal("0"))
        line_tax_diff = invoice.stated_tax_total - line_tax_sum
        if abs(line_tax_diff) > tol:
            if tax_diff is None:
                tax_diff = line_tax_diff
            if "TAX_MISMATCH" not in reasons:
                reasons.append("TAX_MISMATCH")

    if invoice.stated_tax_total is not None:
        effective_tax = invoice.stated_tax_total
    elif has_tax_components:
        effective_tax = tax_components_sum
    elif line_taxes:
        effective_tax = sum(line_taxes, Decimal("0"))
    else:
        effective_tax = Decimal("0")

    # Line total arithmetic vs qty * unit_price
    lines_with_amounts = [
        ln for ln in invoice.lines if ln.quantity is not None and ln.unit_price is not None
    ]
    for line in invoice.lines:
        if (
            line.quantity is not None
            and line.unit_price is not None
            and line.line_total is not None
        ):
            expected_base = (line.quantity * line.unit_price) - (
                line.discount_amount or Decimal("0")
            )
            expected_with_tax = expected_base + (line.tax_amount or Decimal("0"))
            if (
                abs(line.line_total - expected_base) > tol
                and abs(line.line_total - expected_with_tax) > tol
            ):
                if "TOTAL_MISMATCH" not in reasons:
                    reasons.append("TOTAL_MISMATCH")

    base_subtotal: Decimal | None = invoice.subtotal
    if lines_with_amounts and len(lines_with_amounts) == len(invoice.lines):
        computed_lines_subtotal = sum(
            (
                (ln.quantity * ln.unit_price) - (ln.discount_amount or Decimal("0"))  # type: ignore[operator]
                for ln in lines_with_amounts
            ),
            Decimal("0"),
        )
        if base_subtotal is None:
            base_subtotal = computed_lines_subtotal
        elif abs(base_subtotal - computed_lines_subtotal) > tol:
            if "TOTAL_MISMATCH" not in reasons:
                reasons.append("TOTAL_MISMATCH")

    if invoice.grand_total is not None and base_subtotal is not None:
        expected_grand = (
            base_subtotal
            - (invoice.discount_amount or Decimal("0"))
            + effective_tax
            + (invoice.other_charges or Decimal("0"))
        )
        unexplained_total_diff = invoice.grand_total - expected_grand
        if abs(unexplained_total_diff) > tol and "TOTAL_MISMATCH" not in reasons:
            reasons.append("TOTAL_MISMATCH")

    return reasons, tax_diff, unexplained_total_diff


def match_invoice(
    *,
    invoice: InvoiceInput,
    candidate_pos: Sequence[POInput],
    receipts: Sequence[ReceiptInput],
    aliases: Sequence[AliasInput] = (),
    prior_allocations: Sequence[PriorAllocationInput] = (),
    policy: PolicyInput | None = None,
) -> MatchInvoiceOutput:
    """Execute deterministic three-way reconciliation for a single invoice."""
    pol = policy or PolicyInput()
    doc_no = invoice.invoice_number_raw or invoice.invoice_number_norm or invoice.invoice_id
    doc_type = (invoice.doc_type or "INVOICE").upper()
    inv_curr = (invoice.currency or pol.base_currency or "INR").strip().upper()

    # 1. Confirmed duplicate short-circuit (zero allocation, zero exposure)
    if invoice.duplicate_status in ("CONFIRMED_FILE_DUPLICATE", "CONFIRMED_BUSINESS_DUPLICATE"):
        return MatchInvoiceOutput(
            invoice_id=invoice.invoice_id,
            matched_po_id=None,
            status="DUPLICATE",
            severity="HIGH",
            primary_reason_code="CONFIRMED_DUPLICATE",
            reason_codes=["CONFIRMED_DUPLICATE"],
            billed_amount=invoice.grand_total,
            known_exposure_amount=Decimal("0.00"),
            favourable_variance_amount=Decimal("0.00"),
            exposure_unknown=False,
            summary_explanation=(
                f"Document '{doc_no}' is a confirmed duplicate "
                f"({invoice.duplicate_status.lower().replace('_', ' ')}) of invoice "
                f"'{invoice.duplicate_of_invoice_id or 'prior record'}'. "
                "Zero PO capacity allocated."
            ),
            suggested_next_step=(
                "Reject or archive duplicate submission; do not approve for payment."
            ),
        )

    # 2. Cancelled documents -> manual review, zero allocation
    if invoice.is_cancelled or doc_type == "CANCELLED":
        return MatchInvoiceOutput(
            invoice_id=invoice.invoice_id,
            matched_po_id=None,
            status="NEEDS_REVIEW",
            severity="LOW",
            primary_reason_code="CANCELLED_DOCUMENT",
            reason_codes=["CANCELLED_DOCUMENT"],
            billed_amount=invoice.grand_total,
            known_exposure_amount=Decimal("0.00"),
            favourable_variance_amount=Decimal("0.00"),
            exposure_unknown=False,
            summary_explanation=(
                f"Document '{doc_no}' is marked as cancelled. "
                "Zero PO capacity allocated; confirm cancellation status before closing."
            ),
            suggested_next_step="Verify cancellation with supplier and archive if confirmed.",
        )

    # 3. Credit notes / Returns -> manual review, exposure unknown, zero positive allocation
    if doc_type in ("CREDIT_NOTE", "RETURN"):
        reasons_cn: set[str] = {"UNSUPPORTED_DOC_TYPE"}
        unknown_cn: list[str] = [
            f"{doc_type.replace('_', ' ').title()} documents require manual adjustment "
            "review against original invoice/GRN."
        ]
        po_ref = normalize_doc_number(invoice.po_reference_norm or invoice.po_reference_raw)
        matched_cn_po: str | None = None
        if po_ref:
            ref_pos = [
                p
                for p in candidate_pos
                if normalize_doc_number(p.po_number_norm or p.po_number_raw) == po_ref
                and _po_matches_supplier(p, invoice)
            ]
            if len(ref_pos) == 1:
                matched_cn_po = ref_pos[0].purchase_order_id
            elif not ref_pos:
                reasons_cn.add("MISSING_PO")
        else:
            reasons_cn.add("MISSING_PO")

        if invoice.weak_ocr:
            reasons_cn.add("WEAK_OCR")
        if invoice.date_ambiguous:
            reasons_cn.add("DATE_AMBIGUOUS")

        ordered_cn = _ordered_reasons(reasons_cn)
        return MatchInvoiceOutput(
            invoice_id=invoice.invoice_id,
            matched_po_id=matched_cn_po,
            status="NEEDS_REVIEW",
            severity="MEDIUM",
            primary_reason_code=ordered_cn[0],
            reason_codes=ordered_cn,
            billed_amount=invoice.grand_total,
            known_exposure_amount=Decimal("0.00"),
            favourable_variance_amount=Decimal("0.00"),
            exposure_unknown=True,
            unknown_reasons=unknown_cn,
            summary_explanation=(
                f"{doc_type.replace('_', ' ').title()} '{doc_no}' routed to manual review; "
                "credit/return adjustments are not auto-cleared against PO capacity."
            ),
            suggested_next_step=(
                "Link credit/return note to the original invoice and return GRN manually."
            ),
        )

    # Standard Invoice matching
    header_reasons: set[str] = set()
    unknown_reasons: list[str] = []
    exposure_unknown = False

    if invoice.duplicate_status == "POSSIBLE_DUPLICATE":
        header_reasons.add("POSSIBLE_DUPLICATE")
    if invoice.weak_ocr or any(ln.needs_confirmation for ln in invoice.lines):
        header_reasons.add("WEAK_OCR")
    if invoice.date_ambiguous:
        header_reasons.add("DATE_AMBIGUOUS")
    if invoice.supplier_conflict:
        header_reasons.add("SUPPLIER_CONFLICT")
        exposure_unknown = True
        unknown_reasons.append(
            invoice.supplier_conflict_reason
            or "Conflicting supplier name or GSTIN detected on extracted invoice."
        )
    if invoice.grand_total is None:
        header_reasons.add("MISSING_REQUIRED_AMOUNT")
        exposure_unknown = True
        unknown_reasons.append("Invoice grand total is missing or unreadable.")
    if not invoice.lines:
        header_reasons.add("MISSING_LINE_ITEMS")
        exposure_unknown = True
        unknown_reasons.append("No invoice line items were extracted.")

    # Tax & total arithmetic verification
    arith_reasons, tax_diff, unexplained_total_diff = _check_tax_and_totals(
        invoice=invoice, policy=pol
    )
    header_reasons.update(arith_reasons)

    # 4. Supplier & PO linking
    po_ref = normalize_doc_number(invoice.po_reference_norm or invoice.po_reference_raw)
    matched_po: POInput | None = None

    if not po_ref:
        if pol.require_po_for_clearance:
            header_reasons.add("MISSING_PO")
            exposure_unknown = True
            unknown_reasons.append("Invoice does not specify a PO reference number.")
    else:
        ref_pos = [
            p
            for p in candidate_pos
            if normalize_doc_number(p.po_number_norm or p.po_number_raw) == po_ref
        ]
        if not ref_pos:
            if pol.require_po_for_clearance:
                header_reasons.add("MISSING_PO")
                exposure_unknown = True
                unknown_reasons.append(
                    f"Referenced PO '{invoice.po_reference_raw or po_ref}' was not found "
                    "in this workspace."
                )
        else:
            same_supplier_pos = [p for p in ref_pos if _po_matches_supplier(p, invoice)]
            if not same_supplier_pos:
                header_reasons.add("SUPPLIER_MISMATCH")
                exposure_unknown = True
                other_sup = ref_pos[0].supplier_name or ref_pos[0].supplier_id or "another supplier"
                inv_sup_label = invoice.supplier_name or invoice.supplier_id or "unknown"
                unknown_reasons.append(
                    f"PO '{po_ref}' belongs to '{other_sup}', which conflicts with invoice "
                    f"supplier '{inv_sup_label}'. Cross-vendor match rejected."
                )
            elif len(same_supplier_pos) > 1:
                header_reasons.add("AMBIGUOUS_PO")
                exposure_unknown = True
                unknown_reasons.append(
                    f"Multiple purchase orders ({len(same_supplier_pos)}) match '{po_ref}'."
                )
            else:
                matched_po = same_supplier_pos[0]

    # Currency check when PO matched (or base currency mismatch)
    if matched_po is not None:
        po_curr = (matched_po.currency or pol.base_currency or "INR").strip().upper()
        base_curr = (pol.base_currency or "INR").strip().upper()
        if inv_curr != po_curr:
            header_reasons.add("CURRENCY_MISMATCH")
            exposure_unknown = True
            unknown_reasons.append(
                f"Invoice currency ({inv_curr}) differs from PO currency ({po_curr}); "
                "cannot compute reliable exposure without verified FX rate."
            )
            matched_po = None  # Block numeric line matching across mismatched currencies
        elif inv_curr != base_curr:
            header_reasons.add("CURRENCY_MISMATCH")
            exposure_unknown = True
            unknown_reasons.append(
                f"Document currency ({inv_curr}) differs from base currency ({base_curr})."
            )
            matched_po = None
    elif inv_curr != (pol.base_currency or "INR").strip().upper():
        header_reasons.add("CURRENCY_MISMATCH")
        exposure_unknown = True
        unknown_reasons.append(
            f"Invoice currency ({inv_curr}) differs from base currency ({pol.base_currency})."
        )

    # Track consumed PO capacity from prior active allocations (excluding current invoice)
    consumed_by_po_line: dict[str, Decimal] = {}
    for alloc in prior_allocations:
        if not alloc.is_active or alloc.invoice_id == invoice.invoice_id:
            continue
        consumed_by_po_line[alloc.purchase_order_line_id] = (
            consumed_by_po_line.get(alloc.purchase_order_line_id, Decimal("0"))
            + alloc.allocated_qty
        )

    receipt_summaries = (
        _aggregate_po_receipts(
            matched_po=matched_po,
            receipts=receipts,
            aliases=aliases,
            supplier_id=matched_po.supplier_id or invoice.supplier_id,
        )
        if matched_po is not None
        else {}
    )

    line_results: list[MatchLineOutput] = []
    allocations_to_create: list[tuple[str, str, Decimal, str]] = []
    total_qty_exposure = Decimal("0.00")
    total_rate_exposure = Decimal("0.00")
    total_favourable_variance = Decimal("0.00")

    for inv_line in sorted(invoice.lines, key=lambda ln: ln.line_number):
        inv_sku_norm = normalize_sku(inv_line.sku_norm or inv_line.sku_raw)
        inv_unit_norm = normalize_unit(inv_line.unit_norm or inv_line.unit_raw)
        line_out = MatchLineOutput(
            invoice_line_id=inv_line.invoice_line_id,
            line_number=inv_line.line_number,
            sku_raw=inv_line.sku_raw,
            sku_norm=inv_sku_norm or None,
            description_raw=inv_line.description_raw,
            unit_raw=inv_line.unit_raw,
            unit_norm=inv_unit_norm or None,
            current_billed_qty=inv_line.quantity,
            actual_rate=inv_line.unit_price,
            tax_amount=inv_line.tax_amount,
            invoice_source=inv_line.source,
        )

        if inv_line.quantity is None or inv_line.unit_price is None:
            line_out.exposure_unknown = True
            line_out.unknown_reason = "Missing or unreadable line quantity or unit price."
            line_out.reason_codes.append("MISSING_LINE_AMOUNT")
            line_out.explanation = (
                f"Line {inv_line.line_number} is missing numeric quantity or unit price; "
                "manual confirmation required."
            )
            line_out.suggested_next_step = (
                "Enter or verify line quantity and rate from source document."
            )
            exposure_unknown = True
            unknown_reasons.append(line_out.unknown_reason)
            header_reasons.add("MISSING_LINE_AMOUNT")
            if matched_po is not None:
                line_out.sku_candidates = _suggest_sku_candidates(inv_line, matched_po.lines)
            line_results.append(line_out)
            continue

        if inv_line.quantity <= Decimal("0") or inv_line.unit_price < Decimal("0"):
            line_out.exposure_unknown = True
            line_out.unknown_reason = "Line quantity must be positive and unit price non-negative."
            line_out.reason_codes.append("INVALID_LINE_VALUE")
            line_out.explanation = f"Line {inv_line.line_number} has invalid quantity/rate."
            line_out.suggested_next_step = "Review negative or zero quantity/rate on invoice line."
            exposure_unknown = True
            unknown_reasons.append(line_out.unknown_reason)
            header_reasons.add("INVALID_LINE_VALUE")
            line_results.append(line_out)
            continue

        if matched_po is None:
            line_out.exposure_unknown = True
            line_out.unknown_reason = "No linked PO available to evaluate this invoice line."
            line_out.explanation = (
                f"Line {inv_line.line_number} ({_fmt_num(inv_line.quantity)} "
                f"{inv_unit_norm or 'units'} at {_fmt_money(inv_line.unit_price, inv_curr)}) "
                "cannot be verified without a valid linked PO."
            )
            line_out.suggested_next_step = "Link the corresponding PO before approving payment."
            line_results.append(line_out)
            continue

        matched_via, alias_label, po_matches, unit_ambig, unit_reason = (
            _resolve_po_lines_for_invoice_line(
                inv_line=inv_line,
                matched_po=matched_po,
                aliases=aliases,
                supplier_id=matched_po.supplier_id or invoice.supplier_id,
            )
        )
        line_out.matched_via = matched_via
        line_out.alias_label = alias_label

        if matched_via == "unmatched" or not po_matches:
            line_out.exposure_unknown = True
            line_out.unknown_reason = (
                f"Invoice SKU '{inv_line.sku_raw or inv_sku_norm or 'blank'}' "
                f"did not match any line on {matched_po.po_number_raw}."
            )
            line_out.reason_codes.append("UNMATCHED_SKU")
            line_out.sku_candidates = _suggest_sku_candidates(inv_line, matched_po.lines)
            line_out.explanation = (
                f"Line {inv_line.line_number} SKU '{inv_line.sku_raw or inv_sku_norm}' "
                f"not found on {matched_po.po_number_raw}; confirm alias or reject un-ordered item."
            )
            line_out.suggested_next_step = (
                "Approve a supplier SKU alias if equivalent, or raise discrepancy with supplier."
            )
            exposure_unknown = True
            unknown_reasons.append(line_out.unknown_reason)
            header_reasons.add("UNMATCHED_SKU")
            line_results.append(line_out)
            continue

        primary_po_line = po_matches[0][0]
        line_out.matched_po_line_id = primary_po_line.po_line_id
        line_out.matched_po_sku = primary_po_line.sku_norm
        line_out.po_source = primary_po_line.source

        if unit_ambig:
            line_out.ordered_qty = sum((pl.ordered_qty for pl, _ in po_matches), Decimal("0"))
            line_out.expected_rate = primary_po_line.expected_rate
            line_out.exposure_unknown = True
            line_out.unknown_reason = unit_reason or "Unit mismatch without approved conversion."
            line_out.reason_codes.append("UNIT_AMBIGUITY")
            line_out.explanation = (
                f"{_fmt_num(inv_line.quantity)} {inv_unit_norm} billed, whereas "
                f"{matched_po.po_number_raw} specifies {normalize_unit(primary_po_line.unit_norm)} "
                "with no approved pack conversion. Exposure is unknown."
            )
            line_out.suggested_next_step = (
                "Confirm and save an approved pack conversion ratio for this supplier SKU."
            )
            exposure_unknown = True
            unknown_reasons.append(line_out.unknown_reason)
            header_reasons.add("UNIT_AMBIGUITY")
            line_results.append(line_out)
            continue

        # Check GRN unit ambiguity across matched PO lines
        grn_unit_ambig = any(
            receipt_summaries[pl.po_line_id].unit_ambiguous for pl, _ in po_matches
        )
        if grn_unit_ambig:
            line_out.exposure_unknown = True
            line_out.unknown_reason = (
                "GRN receipt unit differs from PO line unit without approved conversion."
            )
            line_out.reason_codes.append("UNIT_AMBIGUITY")
            line_out.explanation = (
                f"GRN receipt unit conflicts with PO unit on {matched_po.po_number_raw}; "
                "exposure is unknown until unit conversion is confirmed."
            )
            line_out.suggested_next_step = "Verify receipt unit conversion against the PO line."
            exposure_unknown = True
            unknown_reasons.append(line_out.unknown_reason)
            header_reasons.add("UNIT_AMBIGUITY")
            line_results.append(line_out)
            continue

        # Convert invoice qty & rate to canonical PO line unit using pack conversion
        conversion_factor = po_matches[0][1]
        billed_qty = inv_line.quantity * conversion_factor
        billed_rate = inv_line.unit_price / conversion_factor

        total_ordered = Decimal("0")
        total_net_accepted = Decimal("0")
        total_prior_billed = Decimal("0")
        total_available = Decimal("0")
        has_any_receipts = False
        grn_sources: list[dict[str, Any]] = []

        per_line_avail: list[tuple[POLineInput, Decimal]] = []
        for pl, _ in po_matches:
            rs = receipt_summaries[pl.po_line_id]
            prior_qty = consumed_by_po_line.get(pl.po_line_id, Decimal("0"))
            remaining_po = max(Decimal("0"), pl.ordered_qty - prior_qty)

            if pol.require_grn_for_clearance:
                remaining_accepted = max(Decimal("0"), rs.net_accepted - prior_qty)
            else:
                remaining_accepted = (
                    remaining_po
                    if not rs.has_events
                    else max(Decimal("0"), rs.net_accepted - prior_qty)
                )

            avail = max(Decimal("0"), min(remaining_po, remaining_accepted))
            total_ordered += pl.ordered_qty
            total_net_accepted += rs.net_accepted
            total_prior_billed += prior_qty
            total_available += avail
            if rs.has_events:
                has_any_receipts = True
            for src in rs.grn_sources:
                if src not in grn_sources:
                    grn_sources.append(src)
            per_line_avail.append((pl, avail))

        unsupported_qty = max(Decimal("0"), billed_qty - total_available)
        supported_qty = billed_qty - unsupported_qty

        # Check optional qty tolerance % (only when receipts exist or GRN not required)
        qty_within_tolerance = False
        if (
            unsupported_qty > Decimal("0")
            and pol.qty_tolerance_pct > Decimal("0")
            and total_available > Decimal("0")
            and (has_any_receipts or not pol.require_grn_for_clearance)
        ):
            allowed_excess = total_available * (pol.qty_tolerance_pct / Decimal("100"))
            if unsupported_qty <= allowed_excess:
                qty_within_tolerance = True

        # Allocate supported_qty deterministically across split PO lines
        remaining_to_alloc = supported_qty
        raw_rate_exposure = Decimal("0")
        raw_favourable = Decimal("0")
        price_mismatched = False
        weighted_expected_sum = Decimal("0")

        for pl, avail in per_line_avail:
            take = min(remaining_to_alloc, avail)
            if take > Decimal("0"):
                consumed_by_po_line[pl.po_line_id] = (
                    consumed_by_po_line.get(pl.po_line_id, Decimal("0")) + take
                )
                remaining_to_alloc -= take
                allocations_to_create.append(
                    (inv_line.invoice_line_id, pl.po_line_id, take, "CONFIRMED")
                )
                weighted_expected_sum += take * pl.expected_rate

                rate_diff = billed_rate - pl.expected_rate
                allowed_rate_diff = pl.expected_rate * (pol.price_tolerance_pct / Decimal("100"))
                if rate_diff > allowed_rate_diff:
                    price_mismatched = True
                    raw_rate_exposure += rate_diff * take
                elif rate_diff < Decimal("0"):
                    raw_favourable += (-rate_diff) * take

        # If supported_qty == 0, still compare billed_rate vs primary expected rate
        if supported_qty == Decimal("0"):
            rate_diff_zero = billed_rate - primary_po_line.expected_rate
            allowed_zero = primary_po_line.expected_rate * (
                pol.price_tolerance_pct / Decimal("100")
            )
            if rate_diff_zero > allowed_zero:
                price_mismatched = True

        if qty_within_tolerance:
            qty_exposure = Decimal("0.00")
            effective_unsupported = Decimal("0.00")
            effective_supported = billed_qty
        else:
            qty_exposure = _quantize_money(unsupported_qty * billed_rate, pol.rounding_mode)
            effective_unsupported = unsupported_qty
            effective_supported = supported_qty

        rate_exposure = _quantize_money(raw_rate_exposure, pol.rounding_mode)
        favourable_rate_diff = _quantize_money(raw_favourable, pol.rounding_mode)
        line_known_exposure = qty_exposure + rate_exposure

        # Determine exact line reason codes
        line_reasons: list[str] = []
        if effective_unsupported > Decimal("0"):
            if pol.require_grn_for_clearance and not has_any_receipts:
                line_reasons.append("MISSING_RECEIPT")
            else:
                if (total_prior_billed + billed_qty) > total_ordered:
                    line_reasons.append("OVER_BILLED_CAPACITY")
                if (
                    pol.require_grn_for_clearance
                    and has_any_receipts
                    and total_net_accepted < total_ordered
                    and max(Decimal("0"), total_net_accepted - total_prior_billed) < billed_qty
                ):
                    line_reasons.append("PARTIAL_DELIVERY")
                elif "OVER_BILLED_CAPACITY" not in line_reasons and pol.require_grn_for_clearance:
                    line_reasons.append("PARTIAL_DELIVERY")

        if price_mismatched:
            line_reasons.append("PRICE_MISMATCH")

        header_reasons.update(line_reasons)

        display_expected_rate = (
            (weighted_expected_sum / supported_qty)
            if supported_qty > Decimal("0")
            else primary_po_line.expected_rate
        )
        display_expected_rate = display_expected_rate.quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )

        # Build human explanation & next step
        po_label = matched_po.po_number_raw or matched_po.po_number_norm
        if not line_reasons:
            if matched_via == "approved_alias":
                line_expl = (
                    f"Matched via approved supplier alias ({alias_label}). "
                    f"{_fmt_num(billed_qty)} units billed and "
                    f"{_fmt_num(total_net_accepted)} accepted "
                    f"against {po_label} at {_fmt_money(display_expected_rate, inv_curr)}."
                )
            else:
                line_expl = (
                    f"All {_fmt_num(billed_qty)} units matched against {po_label} "
                    f"({_fmt_num(total_net_accepted)} accepted) at "
                    f"{_fmt_money(display_expected_rate, inv_curr)}."
                )
            next_step = "No action required."
        else:
            parts: list[str] = []
            if "MISSING_RECEIPT" in line_reasons:
                parts.append(
                    f"{_fmt_num(billed_qty)} units billed at "
                    f"{_fmt_money(billed_rate, inv_curr)} each "
                    f"against {po_label}, but no GRN receipt events are recorded."
                )
            elif "OVER_BILLED_CAPACITY" in line_reasons and "PARTIAL_DELIVERY" not in line_reasons:
                parts.append(
                    f"{_fmt_num(billed_qty)} units billed against {po_label} "
                    f"({_fmt_num(total_prior_billed)} previously billed of "
                    f"{_fmt_num(total_ordered)} ordered). "
                    f"Review the remaining {_fmt_num(effective_unsupported)} units at "
                    f"{_fmt_money(billed_rate, inv_curr)} each."
                )
            elif "PARTIAL_DELIVERY" in line_reasons:
                parts.append(
                    f"{_fmt_num(billed_qty)} units billed. "
                    f"{_fmt_num(total_net_accepted)} accepted "
                    f"against {po_label}. Review the remaining "
                    f"{_fmt_num(effective_unsupported)} units "
                    f"at {_fmt_money(billed_rate, inv_curr)} each."
                )

            if "PRICE_MISMATCH" in line_reasons:
                parts.append(
                    f"Billed rate {_fmt_money(billed_rate, inv_curr)} exceeds PO rate "
                    f"{_fmt_money(display_expected_rate, inv_curr)} across "
                    f"{_fmt_num(effective_supported)} supported units "
                    f"(rate variance {_fmt_money(rate_exposure, inv_curr)})."
                )

            line_expl = " ".join(parts)
            if "MISSING_RECEIPT" in line_reasons:
                next_step = "Upload or confirm GRN receipt before clearing invoice."
            elif "PRICE_MISMATCH" in line_reasons and "PARTIAL_DELIVERY" in line_reasons:
                next_step = (
                    "Hold payment pending GRN for undelivered units and "
                    "supplier credit note for rate variance."
                )
            elif "PRICE_MISMATCH" in line_reasons:
                next_step = (
                    "Request supplier credit note for unit rate overcharge or approve variance."
                )
            elif "OVER_BILLED_CAPACITY" in line_reasons:
                next_step = "Verify duplicate or excess billing against prior invoices on this PO."
            else:
                next_step = "Hold excess units until remaining GRN receipt is recorded."

        line_out.ordered_qty = total_ordered
        line_out.accepted_qty = total_net_accepted
        line_out.previously_billed_qty = total_prior_billed
        line_out.current_billed_qty = billed_qty
        line_out.available_qty = total_available
        line_out.supported_qty = effective_supported
        line_out.unsupported_qty = effective_unsupported
        line_out.expected_rate = display_expected_rate
        line_out.actual_rate = billed_rate
        line_out.qty_exposure = qty_exposure
        line_out.rate_exposure = rate_exposure
        line_out.favourable_rate_diff = favourable_rate_diff
        line_out.line_known_exposure = line_known_exposure
        line_out.reason_codes = line_reasons
        line_out.explanation = line_expl
        line_out.suggested_next_step = next_step
        line_out.grn_sources = grn_sources

        total_qty_exposure += qty_exposure
        total_rate_exposure += rate_exposure
        total_favourable_variance += favourable_rate_diff
        line_results.append(line_out)

    # Header-level positive unexplained total variance (e.g., Scenario 13 tax/total arithmetic +100)
    header_extra_exposure = Decimal("0.00")
    if (
        "TOTAL_MISMATCH" in header_reasons
        and unexplained_total_diff is not None
        and unexplained_total_diff > Decimal("0")
    ):
        header_extra_exposure = _quantize_money(unexplained_total_diff, pol.rounding_mode)

    total_known_exposure = total_qty_exposure + total_rate_exposure + header_extra_exposure
    ordered_codes = _ordered_reasons(header_reasons)

    if not ordered_codes and not exposure_unknown:
        status = "MATCHED"
        primary_code = "MATCHED"
        severity = "NONE"
        summary_expl = (
            f"Invoice '{doc_no}' cleanly matched all {len(line_results)} line(s) against "
            f"{matched_po.po_number_raw if matched_po else 'policy'} within tolerance."
        )
        summary_next = "Cleared for AP settlement."
    else:
        status = "NEEDS_REVIEW"
        primary_code = ordered_codes[0] if ordered_codes else "NEEDS_REVIEW"
        severity = _compute_severity(ordered_codes, total_known_exposure)
        expl_chunks: list[str] = []
        for lr in line_results:
            if lr.reason_codes or lr.exposure_unknown:
                expl_chunks.append(lr.explanation)
        if "TOTAL_MISMATCH" in header_reasons and unexplained_total_diff is not None:
            expl_chunks.append(
                f"Grand total arithmetic differs by "
                f"{_fmt_money(abs(unexplained_total_diff), inv_curr)} "
                "from subtotal, tax, and charges."
            )
        if "TAX_MISMATCH" in header_reasons and tax_diff is not None:
            expl_chunks.append(
                f"Stated tax total differs by {_fmt_money(abs(tax_diff), inv_curr)} "
                "from CGST/SGST/IGST sum."
            )
        if "WEAK_OCR" in header_reasons:
            expl_chunks.append(
                "Low OCR confidence flagged; human confirmation of extracted fields is required."
            )
        if "DATE_AMBIGUOUS" in header_reasons:
            expl_chunks.append(
                f"Invoice date '{invoice.doc_date_raw or ''}' is ambiguous "
                "(DD/MM vs MM/DD); confirm date."
            )
        if "POSSIBLE_DUPLICATE" in header_reasons:
            expl_chunks.append(
                f"Possible duplicate of earlier supplier invoice "
                f"'{invoice.duplicate_of_invoice_id or ''}'."
            )
        if not expl_chunks and unknown_reasons:
            expl_chunks.extend(unknown_reasons)

        summary_expl = (
            " ".join(expl_chunks) if expl_chunks else f"Invoice '{doc_no}' requires manual review."
        )
        if line_step := next(
            (lr.suggested_next_step for lr in line_results if lr.reason_codes), None
        ):
            summary_next = line_step
        elif "SUPPLIER_MISMATCH" in header_reasons or "SUPPLIER_CONFLICT" in header_reasons:
            summary_next = (
                "Verify supplier identity and GSTIN against the referenced purchase order."
            )
        elif "MISSING_PO" in header_reasons:
            summary_next = "Upload the referenced PO or update the PO reference on this invoice."
        elif "AMBIGUOUS_PO" in header_reasons:
            summary_next = "Disambiguate which purchase order this invoice belongs to."
        elif "CURRENCY_MISMATCH" in header_reasons:
            summary_next = "Verify currency and FX rate manually before approving settlement."
        elif "TOTAL_MISMATCH" in header_reasons or "TAX_MISMATCH" in header_reasons:
            summary_next = "Verify invoice tax and grand total arithmetic with supplier."
        elif "WEAK_OCR" in header_reasons or "DATE_AMBIGUOUS" in header_reasons:
            summary_next = (
                "Confirm extracted header/line fields against the source document preview."
            )
        else:
            summary_next = "Review highlighted discrepancies against supporting PO and GRN."

    return MatchInvoiceOutput(
        invoice_id=invoice.invoice_id,
        matched_po_id=matched_po.purchase_order_id if matched_po else None,
        status=status,
        severity=severity,
        primary_reason_code=primary_code,
        reason_codes=ordered_codes,
        billed_amount=invoice.grand_total,
        known_exposure_amount=_quantize_money(total_known_exposure, pol.rounding_mode),
        favourable_variance_amount=_quantize_money(total_favourable_variance, pol.rounding_mode),
        exposure_unknown=exposure_unknown,
        unknown_reasons=unknown_reasons,
        unexplained_total_diff=(
            _quantize_money(unexplained_total_diff, pol.rounding_mode)
            if unexplained_total_diff is not None
            else None
        ),
        tax_diff=(_quantize_money(tax_diff, pol.rounding_mode) if tax_diff is not None else None),
        summary_explanation=summary_expl,
        suggested_next_step=summary_next,
        line_results=line_results,
        allocations_to_create=allocations_to_create,
    )

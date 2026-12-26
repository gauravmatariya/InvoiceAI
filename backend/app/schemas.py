"""Pydantic v2 API and engine contracts with exact Decimal string serialization."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer


def _serialize_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    # Normalize trailing insignificant zeros while keeping fixed decimal string predictability
    normalized = format(value, "f")
    if "." in normalized:
        whole, frac = normalized.split(".", 1)
        frac = frac.rstrip("0")
        if len(frac) < 2:
            frac = frac.ljust(2, "0")
        return f"{whole}.{frac}"
    return f"{normalized}.00"


DecimalStr = Annotated[Decimal, PlainSerializer(_serialize_decimal, return_type=str)]
OptionalDecimalStr = Annotated[
    Decimal | None, PlainSerializer(_serialize_decimal, return_type=str | None)
]


class DocType(StrEnum):
    INVOICE = "INVOICE"
    PO = "PO"
    GRN = "GRN"
    CREDIT_NOTE = "CREDIT_NOTE"
    RETURN = "RETURN"
    CANCELLED = "CANCELLED"
    AUTO = "AUTO"


class CaseStatus(StrEnum):
    MATCHED = "MATCHED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    IN_REVIEW = "IN_REVIEW"
    ON_HOLD = "ON_HOLD"
    RESOLVED_OVERRIDE = "RESOLVED_OVERRIDE"
    STALE = "STALE"
    DUPLICATE = "DUPLICATE"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NONE = "NONE"


class SourcePointer(BaseModel):
    source_file_id: str | None = None
    filename: str | None = None
    doc_type: str | None = None
    page: int | None = None
    sheet: str | None = None
    row: int | None = None
    bbox: dict[str, Any] | None = None  # normalized {x0, y0, x1, y1} 0..1 when real coords exist


class LineCandidateSuggestion(BaseModel):
    purchase_order_line_id: str
    sku_norm: str
    description: str
    score: float
    method: str  # exact | alias | tfidf_char_ngram
    evidence: list[str] = Field(default_factory=list)
    attribute_compatible: bool = True


class ReconciledLineResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    invoice_line_id: str
    line_number: int
    sku_raw: str | None = None
    sku_norm: str | None = None
    description_raw: str | None = None
    unit_raw: str | None = None
    unit_norm: str | None = None
    matched_po_line_id: str | None = None
    matched_po_sku: str | None = None
    matched_via: str | None = None  # exact_sku | approved_alias | manual | unmatched
    alias_label: str | None = None
    ordered_qty: OptionalDecimalStr = None
    accepted_qty: OptionalDecimalStr = None
    previously_billed_qty: OptionalDecimalStr = None
    current_billed_qty: OptionalDecimalStr = None
    available_qty: OptionalDecimalStr = None
    supported_qty: OptionalDecimalStr = None
    unsupported_qty: OptionalDecimalStr = None
    expected_rate: OptionalDecimalStr = None
    actual_rate: OptionalDecimalStr = None
    tax_amount: OptionalDecimalStr = None
    qty_exposure: DecimalStr = Decimal("0.00")
    rate_exposure: DecimalStr = Decimal("0.00")
    favourable_rate_diff: DecimalStr = Decimal("0.00")
    line_known_exposure: DecimalStr = Decimal("0.00")
    exposure_unknown: bool = False
    unknown_reason: str | None = None
    reason_codes: list[str] = Field(default_factory=list)
    explanation: str = ""
    suggested_next_step: str = ""
    invoice_source: SourcePointer | None = None
    po_source: SourcePointer | None = None
    grn_sources: list[SourcePointer] = Field(default_factory=list)
    sku_candidates: list[LineCandidateSuggestion] = Field(default_factory=list)


class UserProfile(BaseModel):
    id: str
    email: str
    full_name: str


class OrganizationOut(BaseModel):
    id: str
    name: str
    slug: str
    base_currency: str
    timezone: str
    retention_days: int
    is_sample: bool
    role: str


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserProfile
    organizations: list[OrganizationOut]
    active_organization_id: str


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=200)
    workspace_name: str = Field(min_length=2, max_length=200)
    base_currency: str = "INR"
    rounding_mode: str = "HALF_UP"
    amount_rounding_tolerance: Decimal = Decimal("0.00")


class LoginRequest(BaseModel):
    email: str
    password: str


class TolerancePolicyOut(BaseModel):
    id: str
    version: int
    is_active: bool
    name: str
    qty_tolerance_pct: DecimalStr
    price_tolerance_pct: DecimalStr
    amount_rounding_tolerance: DecimalStr
    rounding_mode: str
    require_po_for_clearance: bool
    require_grn_for_clearance: bool
    created_at: datetime


class TolerancePolicyUpdate(BaseModel):
    name: str | None = None
    qty_tolerance_pct: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    price_tolerance_pct: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    amount_rounding_tolerance: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    rounding_mode: str = "HALF_UP"
    require_po_for_clearance: bool = True
    require_grn_for_clearance: bool = True


class BatchOut(BaseModel):
    id: str
    title: str
    period_label: str
    status: str
    is_sample: bool
    policy_version: int
    created_at: datetime
    updated_at: datetime
    file_counts: dict[str, int] = Field(default_factory=dict)


class SourceFileOut(BaseModel):
    id: str
    batch_id: str
    filename: str
    declared_doc_type: str
    detected_doc_type: str | None = None
    mime_type: str
    size_bytes: int
    sha256_checksum: str
    status: str
    error_code: str | None = None
    error_message: str | None = None
    page_count: int
    extraction_method: str | None = None
    overall_confidence: float | None = None
    file_deleted_at: datetime | None = None
    created_at: datetime
    preview_available: bool = True


class ExtractionLineEdit(BaseModel):
    line_number: int = Field(ge=1)
    sku_raw: str | None = None
    description_raw: str | None = None
    quantity: Decimal | None = None
    unit_raw: str | None = None
    unit_price: Decimal | None = None
    discount_amount: Decimal | None = None
    tax_amount: Decimal | None = None
    line_total: Decimal | None = None
    source_page: int | None = None
    source_row: int | None = None
    source_sheet: str | None = None
    source_bbox_json: dict[str, Any] | None = None
    confidence: float | None = None
    needs_confirmation: bool = False


class ExtractionEditRequest(BaseModel):
    doc_type: str | None = None
    raw_supplier_name: str | None = None
    raw_gstin: str | None = None
    doc_number_raw: str | None = None
    doc_date_raw: str | None = None
    doc_date_iso: date | None = None
    po_reference_raw: str | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    discount_amount: Decimal | None = None
    cgst_amount: Decimal | None = None
    sgst_amount: Decimal | None = None
    igst_amount: Decimal | None = None
    other_charges: Decimal | None = None
    stated_tax_total: Decimal | None = None
    grand_total: Decimal | None = None
    weak_ocr_confirmed: bool = False
    edit_reason: str = Field(min_length=2, max_length=500)
    lines: list[ExtractionLineEdit]


class SpreadsheetMappingRequest(BaseModel):
    sheet_name: str
    header_row: int = Field(ge=1, le=50)
    doc_type: str
    column_map: dict[str, str]
    save_mapping_name: str | None = None
    supplier_id: str | None = None


class DecisionOut(BaseModel):
    id: str
    action: str
    previous_status: str | None = None
    new_status: str
    actor_label: str
    reason: str
    match_run_id: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ExceptionListItem(BaseModel):
    id: str
    invoice_id: str
    batch_id: str | None = None
    invoice_number: str
    supplier_id: str | None = None
    supplier_name: str
    po_number: str | None = None
    doc_date: date | None = None
    currency: str
    billed_amount: OptionalDecimalStr = None
    known_exposure_amount: DecimalStr
    favourable_variance_amount: DecimalStr
    exposure_unknown: bool
    primary_reason_code: str
    reason_codes: list[str]
    status: str
    severity: str
    is_stale: bool
    assigned_to_user_id: str | None = None
    assigned_to_name: str | None = None
    version: int
    updated_at: datetime
    summary_explanation: str


class ExceptionDetailOut(ExceptionListItem):
    financial_year: str | None = None
    duplicate_status: str
    duplicate_of_invoice_id: str | None = None
    unknown_reasons: list[str]
    resolution_reason: str | None = None
    clarification_draft: str | None = None
    lines: list[ReconciledLineResult]
    decisions: list[DecisionOut]
    source_files: list[SourceFileOut]
    header_extraction: dict[str, Any]
    audit_trail: list[dict[str, Any]]
    latest_match_run_id: str
    policy_version: int


class CaseActionRequest(BaseModel):
    action: str  # ASSIGN | HOLD | REQUEST_CLARIFICATION | RESOLVE_OVERRIDE | REOPEN
    expected_version: int = Field(ge=1)
    reason: str = ""
    assigned_to_user_id: str | None = None
    clarification_draft: str | None = None


class OverviewMetrics(BaseModel):
    unique_invoices_processed: int
    invoices_needing_review: int
    confirmed_matched_invoices: int
    human_override_invoices: int
    known_amount_under_review: DecimalStr
    unknown_exposure_count: int
    reason_breakdown: list[dict[str, Any]]
    currency: str = "INR"

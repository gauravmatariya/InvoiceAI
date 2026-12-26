"""SQLAlchemy 2.0 ORM models for InvoiceAI three-way reconciliation."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    base_currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=365)
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    sample_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(512), nullable=True)
    external_auth_sub: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_membership_org_user"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="ADMIN")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped[User] = relationship("User")
    organization: Mapped[Organization] = relationship("Organization")


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("organization_id", "normalized_name", name="uq_supplier_org_norm_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    gstin: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    vendor_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    default_currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    payment_terms_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class VendorAlias(Base):
    __tablename__ = "vendor_aliases"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "supplier_id",
            "normalized_alias_sku",
            "source_unit",
            name="uq_vendor_alias_sku_unit",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    supplier_id: Mapped[str] = mapped_column(
        ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alias_sku: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_alias_sku: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    canonical_sku: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    alias_description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_unit: Mapped[str] = mapped_column(String(32), nullable=False, default="PCS")
    target_unit: Mapped[str] = mapped_column(String(32), nullable=False, default="PCS")
    pack_conversion: Mapped[Decimal] = mapped_column(
        Numeric(18, 6, asdecimal=True), nullable=False, default=Decimal("1.000000")
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="APPROVED")
    approved_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SavedSpreadsheetMapping(Base):
    __tablename__ = "saved_spreadsheet_mappings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    supplier_id: Mapped[str | None] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sheet_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    header_row: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    column_map_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class TolerancePolicy(Base):
    __tablename__ = "tolerance_policies"
    __table_args__ = (
        UniqueConstraint("organization_id", "version", name="uq_policy_org_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="Strict Default (INR)")
    qty_tolerance_pct: Mapped[Decimal] = mapped_column(
        Numeric(8, 4, asdecimal=True), nullable=False, default=Decimal("0.0000")
    )
    price_tolerance_pct: Mapped[Decimal] = mapped_column(
        Numeric(8, 4, asdecimal=True), nullable=False, default=Decimal("0.0000")
    )
    amount_rounding_tolerance: Mapped[Decimal] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=False, default=Decimal("0.0000")
    )
    rounding_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="HALF_UP")
    require_po_for_clearance: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    require_grn_for_clearance: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ReconciliationBatch(Base):
    __tablename__ = "reconciliation_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    period_label: Mapped[str] = mapped_column(String(64), nullable=False, default="FY 2025-26")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT", index=True)
    policy_id: Mapped[str] = mapped_column(
        ForeignKey("tolerance_policies.id", ondelete="RESTRICT"), nullable=False
    )
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class SourceFile(Base):
    __tablename__ = "source_files"
    __table_args__ = (
        Index("ix_source_files_org_checksum", "organization_id", "sha256_checksum"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    declared_doc_type: Mapped[str] = mapped_column(String(32), nullable=False, default="AUTO")
    detected_doc_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_provider: Mapped[str] = mapped_column(String(32), nullable=False, default="local")
    storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    file_deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="UPLOADED", index=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    extraction_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    overall_confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4, asdecimal=True), nullable=True
    )
    uploaded_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ExtractionVersion(Base):
    __tablename__ = "extraction_versions"
    __table_args__ = (
        UniqueConstraint("source_file_id", "version_number", name="uq_extraction_file_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_file_id: Mapped[str] = mapped_column(
        ForeignKey("source_files.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    extracted_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    edited_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    edit_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class DocumentHeader(Base):
    __tablename__ = "document_headers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_file_id: Mapped[str] = mapped_column(
        ForeignKey("source_files.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_version_id: Mapped[str] = mapped_column(
        ForeignKey("extraction_versions.id", ondelete="CASCADE"), nullable=False
    )
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    supplier_id: Mapped[str | None] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    raw_supplier_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    raw_gstin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    doc_number_raw: Mapped[str | None] = mapped_column(String(120), nullable=True)
    doc_number_norm: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    financial_year: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    doc_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    doc_date_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    date_ambiguous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    po_reference_raw: Mapped[str | None] = mapped_column(String(120), nullable=True)
    po_reference_norm: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(18, 4, asdecimal=True), nullable=True)
    discount_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    cgst_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    sgst_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    igst_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    other_charges: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    stated_tax_total: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    grand_total: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    is_cancelled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    weak_ocr: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_bbox_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    lines: Mapped[list[DocumentLine]] = relationship(
        "DocumentLine", back_populates="header", cascade="all, delete-orphan"
    )


class DocumentLine(Base):
    __tablename__ = "document_lines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    header_id: Mapped[str] = mapped_column(
        ForeignKey("document_headers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sku_raw: Mapped[str | None] = mapped_column(String(120), nullable=True)
    sku_norm: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    description_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    hsn_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4, asdecimal=True), nullable=True)
    quantity_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    unit_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    unit_price_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    discount_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    tax_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    line_total: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_sheet: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_bbox_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4, asdecimal=True), nullable=True
    )
    needs_confirmation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    header: Mapped[DocumentHeader] = relationship("DocumentHeader", back_populates="lines")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "supplier_id", "po_number_norm", name="uq_po_org_sup_num"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    supplier_id: Mapped[str | None] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_header_id: Mapped[str | None] = mapped_column(
        ForeignKey("document_headers.id", ondelete="SET NULL"), nullable=True
    )
    po_number_raw: Mapped[str] = mapped_column(String(120), nullable=False)
    po_number_norm: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    financial_year: Mapped[str | None] = mapped_column(String(16), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    lines: Mapped[list[PurchaseOrderLine]] = relationship(
        "PurchaseOrderLine", back_populates="purchase_order", cascade="all, delete-orphan"
    )


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    purchase_order_id: Mapped[str] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sku_norm: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    attributes_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    ordered_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4, asdecimal=True), nullable=False)
    unit_norm: Mapped[str] = mapped_column(String(32), nullable=False, default="PCS")
    expected_rate: Mapped[Decimal] = mapped_column(Numeric(18, 4, asdecimal=True), nullable=False)
    tax_rate: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 4, asdecimal=True), nullable=True
    )
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_sheet: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_bbox_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    purchase_order: Mapped[PurchaseOrder] = relationship("PurchaseOrder", back_populates="lines")


class ReceiptEvent(Base):
    __tablename__ = "receipt_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    purchase_order_id: Mapped[str | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    purchase_order_line_id: Mapped[str | None] = mapped_column(
        ForeignKey("purchase_order_lines.id", ondelete="SET NULL"), nullable=True, index=True
    )
    supplier_id: Mapped[str | None] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True
    )
    source_header_id: Mapped[str | None] = mapped_column(
        ForeignKey("document_headers.id", ondelete="SET NULL"), nullable=True
    )
    grn_number_raw: Mapped[str] = mapped_column(String(120), nullable=False)
    grn_number_norm: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    sku_norm: Mapped[str | None] = mapped_column(String(120), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24), nullable=False, default="ACCEPTED")
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4, asdecimal=True), nullable=False)
    unit_norm: Mapped[str] = mapped_column(String(32), nullable=False, default="PCS")
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_sheet: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_bbox_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_header_id: Mapped[str] = mapped_column(
        ForeignKey("document_headers.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    supplier_id: Mapped[str | None] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    purchase_order_id: Mapped[str | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_number_raw: Mapped[str | None] = mapped_column(String(120), nullable=True)
    invoice_number_norm: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    financial_year: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    duplicate_status: Mapped[str] = mapped_column(String(36), nullable=False, default="UNIQUE")
    duplicate_of_invoice_id: Mapped[str | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    source_header: Mapped[DocumentHeader] = relationship("DocumentHeader")


class MatchRun(Base):
    __tablename__ = "match_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    policy_id: Mapped[str] = mapped_column(
        ForeignKey("tolerance_policies.id", ondelete="RESTRICT"), nullable=False
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="COMPLETED")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class Allocation(Base):
    __tablename__ = "allocations"
    __table_args__ = (
        UniqueConstraint(
            "match_run_id",
            "invoice_line_id",
            "purchase_order_line_id",
            name="uq_allocation_run_invline_poline",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    match_run_id: Mapped[str] = mapped_column(
        ForeignKey("match_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invoice_line_id: Mapped[str] = mapped_column(
        ForeignKey("document_lines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    purchase_order_line_id: Mapped[str] = mapped_column(
        ForeignKey("purchase_order_lines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    allocated_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4, asdecimal=True), nullable=False)
    allocation_kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default="CONFIRMED"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ExceptionCase(Base):
    __tablename__ = "exception_cases"
    __table_args__ = (
        UniqueConstraint("organization_id", "invoice_id", name="uq_exception_org_invoice"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    latest_match_run_id: Mapped[str] = mapped_column(
        ForeignKey("match_runs.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="NEEDS_REVIEW", index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="MEDIUM", index=True)
    primary_reason_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    reason_codes_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    billed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=True
    )
    known_exposure_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=False, default=Decimal("0.0000")
    )
    favourable_variance_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4, asdecimal=True), nullable=False, default=Decimal("0.0000")
    )
    exposure_unknown: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    unknown_reasons_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    assigned_to_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    clarification_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    line_results_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    summary_explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, index=True
    )


class Decision(Base):
    __tablename__ = "decisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    exception_case_id: Mapped[str] = mapped_column(
        ForeignKey("exception_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    match_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("match_runs.id", ondelete="SET NULL"), nullable=True
    )
    actor_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_label: Mapped[str] = mapped_column(String(200), nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_label: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_value_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    new_value_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class ImportJob(Base):
    __tablename__ = "import_jobs"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key", name="uq_import_job_idempotency"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    total_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    step_label: Mapped[str] = mapped_column(String(120), nullable=False, default="Queued")
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

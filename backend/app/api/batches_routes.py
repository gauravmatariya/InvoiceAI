"""Batches, file upload validation, OCR/spreadsheet mapping, extraction edits, and reconciliation routes."""

from __future__ import annotations

import json
import mimetypes
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from backend.app.api.deps import get_workspace_context, require_write_workspace
from backend.app.auth import AuthContext
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.engine.reconcile_service import materialize_document_records, run_reconciliation
from backend.app.extraction.pdf_extractor import (
    PDFExtractionError,
    extract_pdf_layout,
    parse_ocr_payload,
)
from backend.app.extraction.spreadsheet_extractor import (
    inspect_spreadsheet,
    parse_mapped_spreadsheet,
)
from backend.app.extraction.validators import validate_upload_bytes
from backend.app.models import (
    AuditEvent,
    DocumentHeader,
    ExceptionCase,
    ExtractionVersion,
    ImportJob,
    Invoice,
    ReconciliationBatch,
    SavedSpreadsheetMapping,
    SourceFile,
    TolerancePolicy,
)
from backend.app.schemas import (
    BatchOut,
    ExtractionEditRequest,
    SourceFileOut,
    SpreadsheetMappingRequest,
)
from backend.app.storage import compute_sha256, get_storage_provider

router = APIRouter(prefix="/api", tags=["batches"])

FIXTURES_FILES_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "files"


class BatchCreateBody(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    period_label: str = Field(default="FY 2025-26", max_length=64)


class SignedUploadInitBody(BaseModel):
    filename: str
    mime_type: str
    size_bytes: int = Field(ge=1)
    sha256_checksum: str = Field(min_length=64, max_length=64)
    declared_doc_type: str = "AUTO"


class SignedUploadCompleteBody(BaseModel):
    file_id: str
    sha256_checksum: str = Field(min_length=64, max_length=64)
    ocr_pages: list[dict[str, Any]] | None = None


class OcrSubmitBody(BaseModel):
    pages: list[dict[str, Any]]


class ReconcileBatchBody(BaseModel):
    idempotency_key: str | None = None


def _sf_to_out(sf: SourceFile) -> SourceFileOut:
    return SourceFileOut(
        id=sf.id,
        batch_id=sf.batch_id,
        filename=sf.filename,
        declared_doc_type=sf.declared_doc_type,
        detected_doc_type=sf.detected_doc_type,
        mime_type=sf.mime_type,
        size_bytes=sf.size_bytes,
        sha256_checksum=sf.sha256_checksum,
        status=sf.status,
        error_code=sf.error_code,
        error_message=sf.error_message,
        page_count=sf.page_count,
        extraction_method=sf.extraction_method,
        overall_confidence=float(sf.overall_confidence) if sf.overall_confidence is not None else None,
        file_deleted_at=sf.file_deleted_at,
        created_at=sf.created_at,
        preview_available=bool(sf.storage_key) and sf.file_deleted_at is None,
    )


def _compute_file_counts(files: list[SourceFile]) -> dict[str, int]:
    counts = {"accepted": 0, "duplicate": 0, "incomplete": 0, "rejected": 0}
    for f in files:
        st = (f.status or "").upper()
        if st in ("REJECTED", "FAILED", "ERROR"):
            counts["rejected"] += 1
        elif st in ("DUPLICATE", "CONFIRMED_DUPLICATE"):
            counts["duplicate"] += 1
        elif st in ("NEEDS_OCR", "NEEDS_MAPPING", "INCOMPLETE", "UPLOADED", "PARSING"):
            counts["incomplete"] += 1
        else:
            counts["accepted"] += 1
    return counts


def _get_active_policy(db: Session, org_id: str) -> TolerancePolicy:
    policy = db.scalar(
        select(TolerancePolicy)
        .where(
            TolerancePolicy.organization_id == org_id,
            TolerancePolicy.is_active.is_(True),
        )
        .order_by(TolerancePolicy.version.desc())
    )
    if policy is None:
        policy = TolerancePolicy(organization_id=org_id, version=1, is_active=True)
        db.add(policy)
        db.flush()
    return policy


def _normalize_frontend_column_map(col_map: dict[str, str]) -> dict[str, str]:
    mapped = dict(col_map)
    if "po_number" in mapped and "po_reference" not in mapped:
        mapped["po_reference"] = mapped.pop("po_number")
    return mapped


def _to_frontend_column_map(col_map: dict[str, str]) -> dict[str, str]:
    out = dict(col_map)
    if "po_reference" in out and "po_number" not in out:
        out["po_number"] = out.pop("po_reference")
    return out


def _combine_spreadsheet_docs(docs: list[dict[str, Any]], doc_type: str) -> dict[str, Any]:
    if not docs:
        return {
            "doc_type": doc_type,
            "extraction_method": "spreadsheet",
            "lines": [],
            "warnings": [],
        }
    if len(docs) == 1:
        return docs[0]
    first = dict(docs[0])
    combined_lines: list[dict[str, Any]] = []
    combined_warnings: list[Any] = []
    for d in docs:
        doc_num = d.get("doc_number_raw")
        po_ref = d.get("po_reference_raw")
        sup_name = d.get("raw_supplier_name")
        sup_gstin = d.get("raw_gstin")
        for ln in d.get("lines") or []:
            ln_copy = dict(ln)
            ln_copy["line_number"] = len(combined_lines) + 1
            if doc_type == "PO" and doc_num and not ln_copy.get("po_number"):
                ln_copy["po_number"] = doc_num
            if doc_type == "GRN" and doc_num and not ln_copy.get("grn_number"):
                ln_copy["grn_number"] = doc_num
            if po_ref and not ln_copy.get("po_number"):
                ln_copy["po_number"] = po_ref
            if sup_name and not ln_copy.get("supplier_name"):
                ln_copy["supplier_name"] = sup_name
            if sup_gstin and not ln_copy.get("gstin"):
                ln_copy["gstin"] = sup_gstin
            combined_lines.append(ln_copy)
        combined_warnings.extend(d.get("warnings") or [])
    first["lines"] = combined_lines
    first["warnings"] = combined_warnings
    return first


def _process_validated_file_content(
    db: Session,
    *,
    ctx: AuthContext,
    sf: SourceFile,
    content: bytes,
    ext: str,
    ocr_pages: list[dict[str, Any]] | None = None,
) -> None:
    declared = sf.declared_doc_type or "AUTO"

    # Check if byte-identical non-rejected file already exists in workspace
    prior_same_bytes = db.scalar(
        select(SourceFile).where(
            SourceFile.organization_id == ctx.organization_id,
            SourceFile.sha256_checksum == sf.sha256_checksum,
            SourceFile.id != sf.id,
            SourceFile.status.notin_(["REJECTED", "FAILED"]),
        )
    )

    if ext == ".pdf":
        if ocr_pages:
            payload = parse_ocr_payload(ocr_pages, declared_doc_type=declared)
            sf.extraction_method = "ocr_tesseract"
        else:
            try:
                payload = extract_pdf_layout(content, declared_doc_type=declared)
            except PDFExtractionError as exc:
                sf.status = "REJECTED"
                sf.error_code = exc.error_code
                sf.error_message = exc.message
                return
            sf.extraction_method = "pdf_text"

        sf.page_count = int(payload.get("page_count") or sf.page_count or 1)
        if payload.get("overall_confidence") is not None:
            sf.overall_confidence = Decimal(str(payload["overall_confidence"]))
        if payload.get("needs_ocr"):
            sf.detected_doc_type = payload.get("doc_type") or (
                declared if declared != "AUTO" else "INVOICE"
            )
            sf.status = "NEEDS_OCR"
            return

        sf.status = "DUPLICATE" if prior_same_bytes is not None else "EXTRACTED"
        materialize_document_records(
            db,
            ctx.organization_id,
            sf,
            payload,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            commit=False,
        )
        if prior_same_bytes is not None:
            sf.status = "DUPLICATE"
        return

    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        if ocr_pages:
            payload = parse_ocr_payload(ocr_pages, declared_doc_type=declared)
            sf.extraction_method = "image_ocr"
            if payload.get("overall_confidence") is not None:
                sf.overall_confidence = Decimal(str(payload["overall_confidence"]))
            sf.status = "DUPLICATE" if prior_same_bytes is not None else "EXTRACTED"
            materialize_document_records(
                db,
                ctx.organization_id,
                sf,
                payload,
                actor_user_id=ctx.user_id,
                actor_label=ctx.full_name,
                commit=False,
            )
            if prior_same_bytes is not None:
                sf.status = "DUPLICATE"
        else:
            sf.detected_doc_type = declared if declared != "AUTO" else "INVOICE"
            sf.extraction_method = "image_ocr"
            sf.status = "NEEDS_OCR"
        return

    if ext in (".csv", ".xlsx"):
        info = inspect_spreadsheet(sf.filename, content)
        sheet_name = str(info.get("selected_sheet") or "CSV")
        header_row = int(info.get("suggested_header_row") or 1)
        suggested_type = str(info.get("suggested_doc_type") or "UNKNOWN")
        effective_type = declared if declared != "AUTO" else (
            suggested_type if suggested_type != "UNKNOWN" else "GRN"
        )
        sf.detected_doc_type = effective_type
        sf.extraction_method = ext.lstrip(".")
        col_map = dict(info.get("column_map") or {})
        has_warnings = bool(
            info.get("formula_warnings")
            or info.get("date_warnings")
            or info.get("decimal_warnings")
        )
        has_required = bool(
            col_map.get("doc_number") and col_map.get("sku") and col_map.get("quantity")
        )

        if has_required and not has_warnings and ext == ".csv":
            docs = parse_mapped_spreadsheet(
                sf.filename,
                content,
                sheet_name=sheet_name,
                header_row=header_row,
                doc_type=effective_type,
                column_map=col_map,
                max_rows=get_settings().max_spreadsheet_rows,
            )
            if docs:
                combined = _combine_spreadsheet_docs(docs, effective_type)
                sf.status = "DUPLICATE" if prior_same_bytes is not None else "EXTRACTED"
                materialize_document_records(
                    db,
                    ctx.organization_id,
                    sf,
                    combined,
                    actor_user_id=ctx.user_id,
                    actor_label=ctx.full_name,
                    commit=False,
                )
                if prior_same_bytes is not None:
                    sf.status = "DUPLICATE"
                return

        sf.status = "NEEDS_MAPPING"
        return


@router.get("/batches")
def list_batches(
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    batches = db.scalars(
        select(ReconciliationBatch)
        .where(ReconciliationBatch.organization_id == ctx.organization_id)
        .order_by(ReconciliationBatch.created_at.desc())
    ).all()
    if not batches:
        return []
    batch_ids = [b.id for b in batches]
    files = db.scalars(
        select(SourceFile)
        .where(
            SourceFile.organization_id == ctx.organization_id,
            SourceFile.batch_id.in_(batch_ids),
        )
        .order_by(SourceFile.created_at.asc())
    ).all()
    files_by_batch: dict[str, list[SourceFile]] = {}
    for f in files:
        files_by_batch.setdefault(f.batch_id, []).append(f)

    policy_versions = {
        p.id: p.version
        for p in db.scalars(
            select(TolerancePolicy).where(TolerancePolicy.organization_id == ctx.organization_id)
        ).all()
    }

    out = []
    for b in batches:
        b_files = files_by_batch.get(b.id, [])
        out.append(
            {
                "id": b.id,
                "title": b.title,
                "period_label": b.period_label,
                "status": b.status,
                "is_sample": b.is_sample,
                "policy_version": policy_versions.get(b.policy_id, 1),
                "created_at": b.created_at,
                "updated_at": b.updated_at,
                "file_counts": _compute_file_counts(b_files),
                "files": [_sf_to_out(f).model_dump() for f in b_files],
            }
        )
    return out


@router.post("/batches", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
def create_batch(
    payload: BatchCreateBody,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> BatchOut:
    policy = _get_active_policy(db, ctx.organization_id)
    batch = ReconciliationBatch(
        organization_id=ctx.organization_id,
        title=payload.title.strip(),
        period_label=payload.period_label.strip() or "FY 2025-26",
        status="DRAFT",
        policy_id=policy.id,
        is_sample=ctx.is_sample,
        created_by_user_id=ctx.user_id,
    )
    db.add(batch)
    db.commit()
    return BatchOut(
        id=batch.id,
        title=batch.title,
        period_label=batch.period_label,
        status=batch.status,
        is_sample=batch.is_sample,
        policy_version=policy.version,
        created_at=batch.created_at,
        updated_at=batch.updated_at,
        file_counts={"accepted": 0, "duplicate": 0, "incomplete": 0, "rejected": 0},
    )


@router.post("/batches/{batch_id}/upload", response_model=list[SourceFileOut])
async def upload_batch_files(
    batch_id: str,
    files: list[UploadFile] = File(...),
    declared_doc_type: str = Form(default="AUTO"),
    ocr_payload_json: str | None = Form(default=None),
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> list[SourceFileOut]:
    batch = db.scalar(
        select(ReconciliationBatch).where(
            ReconciliationBatch.id == batch_id,
            ReconciliationBatch.organization_id == ctx.organization_id,
        )
    )
    if batch is None:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "Batch not found."})

    settings = get_settings()
    existing_count = (
        db.scalar(
            select(func.count(SourceFile.id)).where(SourceFile.batch_id == batch.id)
        )
        or 0
    )
    if existing_count + len(files) > settings.max_batch_files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "BATCH_FILE_LIMIT",
                "message": f"Batch exceeds maximum limit of {settings.max_batch_files} files.",
            },
        )

    parsed_ocr_pages: list[dict[str, Any]] | None = None
    if ocr_payload_json:
        try:
            loaded = json.loads(ocr_payload_json)
            parsed_ocr_pages = loaded.get("pages") if isinstance(loaded, dict) else loaded
        except json.JSONDecodeError:
            parsed_ocr_pages = None

    storage = get_storage_provider(settings)
    results: list[SourceFileOut] = []

    for upload in files:
        fname = Path(upload.filename or "upload.bin").name[:250]
        content = await upload.read()
        checksum = compute_sha256(content)
        val_res = validate_upload_bytes(
            fname,
            content,
            max_bytes=settings.max_direct_upload_bytes,
            max_pdf_pages=settings.max_pdf_pages,
            max_zip_uncompressed_bytes=settings.max_zip_uncompressed_bytes,
        )

        if not val_res.is_valid:
            sf_rejected = SourceFile(
                organization_id=ctx.organization_id,
                batch_id=batch.id,
                filename=fname,
                declared_doc_type=declared_doc_type.upper(),
                detected_doc_type=None,
                mime_type=upload.content_type or "application/octet-stream",
                size_bytes=len(content),
                sha256_checksum=checksum,
                storage_provider=storage.provider_name,
                storage_key=None,
                status="REJECTED",
                error_code=val_res.error_code,
                error_message=val_res.error_message,
                page_count=val_res.page_count or 0,
                uploaded_by_user_id=ctx.user_id,
            )
            db.add(sf_rejected)
            db.flush()
            results.append(_sf_to_out(sf_rejected))
            continue

        file_id = str(uuid.uuid4())
        ext = Path(fname).suffix.lower()
        storage_key = f"workspaces/{ctx.organization_id}/batches/{batch.id}/{file_id}{ext}"
        storage.put_bytes(storage_key, content, val_res.mime_type)

        sf = SourceFile(
            id=file_id,
            organization_id=ctx.organization_id,
            batch_id=batch.id,
            filename=fname,
            declared_doc_type=declared_doc_type.upper(),
            detected_doc_type=None,
            mime_type=val_res.mime_type,
            size_bytes=len(content),
            sha256_checksum=checksum,
            storage_provider=storage.provider_name,
            storage_key=storage_key,
            status="UPLOADED",
            page_count=val_res.page_count or 1,
            uploaded_by_user_id=ctx.user_id,
        )
        db.add(sf)
        db.flush()

        _process_validated_file_content(
            db,
            ctx=ctx,
            sf=sf,
            content=content,
            ext=ext,
            ocr_pages=parsed_ocr_pages,
        )
        results.append(_sf_to_out(sf))

    batch.updated_at = datetime.now(UTC)
    db.commit()
    return results


@router.post("/batches/{batch_id}/signed-upload/init")
def init_signed_upload(
    batch_id: str,
    payload: SignedUploadInitBody,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    batch = db.scalar(
        select(ReconciliationBatch).where(
            ReconciliationBatch.id == batch_id,
            ReconciliationBatch.organization_id == ctx.organization_id,
        )
    )
    if batch is None:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "Batch not found."})

    settings = get_settings()
    if payload.size_bytes > settings.max_signed_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "code": "FILE_TOO_LARGE",
                "message": f"File exceeds maximum signed upload size ({settings.max_signed_upload_bytes} bytes).",
            },
        )

    storage = get_storage_provider(settings)
    file_id = str(uuid.uuid4())
    fname = Path(payload.filename).name[:250]
    ext = Path(fname).suffix.lower()
    storage_key = f"workspaces/{ctx.organization_id}/batches/{batch.id}/{file_id}{ext}"

    signed = storage.create_signed_upload(storage_key, payload.mime_type)
    if signed is None:
        return {
            "mode": "direct",
            "max_direct_bytes": settings.max_direct_upload_bytes,
            "file_id": file_id,
        }

    sf = SourceFile(
        id=file_id,
        organization_id=ctx.organization_id,
        batch_id=batch.id,
        filename=fname,
        declared_doc_type=payload.declared_doc_type.upper(),
        mime_type=payload.mime_type,
        size_bytes=payload.size_bytes,
        sha256_checksum=payload.sha256_checksum.lower(),
        storage_provider=signed.provider,
        storage_key=storage_key,
        status="UPLOADED",
        uploaded_by_user_id=ctx.user_id,
    )
    db.add(sf)
    db.commit()
    return {
        "mode": "signed",
        "file_id": file_id,
        "upload_url": signed.upload_url,
        "method": signed.method,
        "headers": signed.headers,
    }


@router.post("/batches/{batch_id}/signed-upload/complete", response_model=SourceFileOut)
def complete_signed_upload(
    batch_id: str,
    payload: SignedUploadCompleteBody,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> SourceFileOut:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == payload.file_id,
            SourceFile.batch_id == batch_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None or not sf.storage_key:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Pending signed upload not found."})

    settings = get_settings()
    storage = get_storage_provider(settings)
    content = storage.get_bytes(sf.storage_key)
    actual_sha = compute_sha256(content)
    if actual_sha != payload.sha256_checksum.lower() or actual_sha != sf.sha256_checksum.lower():
        storage.delete_object(sf.storage_key)
        sf.status = "REJECTED"
        sf.storage_key = None
        sf.error_code = "CHECKSUM_MISMATCH"
        sf.error_message = "Uploaded object checksum does not match declared SHA-256 digest."
        db.commit()
        raise HTTPException(status_code=422, detail={"code": sf.error_code, "message": sf.error_message})

    val_res = validate_upload_bytes(
        sf.filename,
        content,
        max_bytes=settings.max_signed_upload_bytes,
        max_pdf_pages=settings.max_pdf_pages,
        max_zip_uncompressed_bytes=settings.max_zip_uncompressed_bytes,
    )
    if not val_res.is_valid:
        storage.delete_object(sf.storage_key)
        sf.status = "REJECTED"
        sf.storage_key = None
        sf.error_code = val_res.error_code
        sf.error_message = val_res.error_message
        db.commit()
        return _sf_to_out(sf)

    sf.size_bytes = len(content)
    sf.mime_type = val_res.mime_type
    _process_validated_file_content(
        db,
        ctx=ctx,
        sf=sf,
        content=content,
        ext=Path(sf.filename).suffix.lower(),
        ocr_pages=payload.ocr_pages,
    )
    db.commit()
    return _sf_to_out(sf)


@router.post("/files/{file_id}/ocr", response_model=SourceFileOut)
def submit_file_ocr(
    file_id: str,
    payload: OcrSubmitBody,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> SourceFileOut:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == file_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Source file not found."})

    declared = sf.declared_doc_type or "AUTO"
    ext_payload = parse_ocr_payload(payload.pages, declared_doc_type=declared)
    sf.extraction_method = "ocr_tesseract"
    if ext_payload.get("overall_confidence") is not None:
        sf.overall_confidence = Decimal(str(ext_payload["overall_confidence"]))
    sf.page_count = int(ext_payload.get("page_count") or len(payload.pages) or 1)
    sf.status = "EXTRACTED"

    materialize_document_records(
        db,
        ctx.organization_id,
        sf,
        ext_payload,
        actor_user_id=ctx.user_id,
        actor_label=ctx.full_name,
        commit=True,
    )
    db.refresh(sf)
    return _sf_to_out(sf)


def _read_source_bytes_for_file(sf: SourceFile) -> bytes:
    if sf.file_deleted_at is not None or not sf.storage_key:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail={
                "code": "FILE_DELETED",
                "message": "Original source binary is no longer stored (deleted per workspace retention policy).",
            },
        )
    if sf.storage_key.startswith("sample_fixture://"):
        name = sf.storage_key.split("sample_fixture://", 1)[1]
        if "/" in name or "\\" in name or ".." in name:
            raise HTTPException(status_code=404, detail={"code": "SOURCE_FILE_MISSING", "message": "Invalid fixture key."})
        target = FIXTURES_FILES_DIR / name
        if not target.is_file():
            raise HTTPException(status_code=404, detail={"code": "SOURCE_FILE_MISSING", "message": "Sample fixture file missing."})
        return target.read_bytes()

    storage = get_storage_provider()
    try:
        return storage.get_bytes(sf.storage_key)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "SOURCE_FILE_MISSING", "message": "Source file could not be loaded from storage."},
        ) from exc


@router.get("/files/{file_id}/spreadsheet-preview")
def get_spreadsheet_preview(
    file_id: str,
    sheet_name: str | None = Query(default=None),
    header_row: int | None = Query(default=None, ge=1, le=50),
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == file_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Source file not found."})

    content = _read_source_bytes_for_file(sf)
    info = inspect_spreadsheet(sf.filename, content)
    sheet_names = list(info.get("sheet_names") or ["CSV"])
    active_sheet = sheet_name if sheet_name in sheet_names else str(info.get("selected_sheet") or sheet_names[0])
    sheets_meta = info.get("sheets") or {}
    meta = sheets_meta.get(active_sheet) or {}

    eff_header_row = header_row or int(meta.get("suggested_header_row") or info.get("suggested_header_row") or 1)
    preview_raw_rows: list[list[Any]] = list(meta.get("preview_rows") or info.get("preview_rows") or [])

    # Extract headers and record dicts cleanly around eff_header_row
    if preview_raw_rows and eff_header_row <= len(preview_raw_rows):
        headers = [str(c) if c is not None else f"Column {i+1}" for i, c in enumerate(preview_raw_rows[eff_header_row - 1])]
        data_slice = preview_raw_rows[eff_header_row:]
    else:
        headers = list(meta.get("headers") or info.get("headers") or [])
        data_slice = preview_raw_rows[1:] if len(preview_raw_rows) > 1 else []

    row_dicts: list[dict[str, str]] = []
    for r in data_slice[:10]:
        rec: dict[str, str] = {}
        for idx, h in enumerate(headers):
            key = h or f"Col_{idx+1}"
            rec[key] = "" if idx >= len(r) or r[idx] is None else str(r[idx])
        row_dicts.append(rec)

    warnings: list[str] = []
    for bucket in ("formula_warnings", "date_warnings", "decimal_warnings"):
        for w in info.get(bucket) or []:
            if isinstance(w, dict) and w.get("message"):
                warnings.append(str(w["message"]))
            elif isinstance(w, str):
                warnings.append(w)

    saved = db.scalars(
        select(SavedSpreadsheetMapping)
        .where(SavedSpreadsheetMapping.organization_id == ctx.organization_id)
        .order_by(SavedSpreadsheetMapping.created_at.desc())
    ).all()

    return {
        "source_file_id": sf.id,
        "filename": sf.filename,
        "sheets": sheet_names,
        "active_sheet": active_sheet,
        "header_row": eff_header_row,
        "headers": headers,
        "rows": row_dicts,
        "raw_rows": [[("" if c is None else str(c)) for c in r] for r in preview_raw_rows],
        "suggested_doc_type": meta.get("suggested_doc_type") or info.get("suggested_doc_type"),
        "suggested_map": _to_frontend_column_map(dict(meta.get("column_map") or info.get("column_map") or {})),
        "warnings": warnings,
        "saved_mappings": [
            {
                "id": m.id,
                "name": m.name,
                "doc_type": m.doc_type,
                "sheet_name": m.sheet_name,
                "header_row": m.header_row,
                "column_map_json": _to_frontend_column_map(m.column_map_json or {}),
                "supplier_id": m.supplier_id,
            }
            for m in saved
        ],
    }


@router.post("/files/{file_id}/spreadsheet-map", response_model=SourceFileOut)
def apply_spreadsheet_mapping(
    file_id: str,
    payload: SpreadsheetMappingRequest,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> SourceFileOut:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == file_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Source file not found."})

    content = _read_source_bytes_for_file(sf)
    backend_map = _normalize_frontend_column_map(payload.column_map)
    try:
        docs = parse_mapped_spreadsheet(
            sf.filename,
            content,
            sheet_name=payload.sheet_name,
            header_row=payload.header_row,
            doc_type=payload.doc_type.upper(),
            column_map=backend_map,
            max_rows=get_settings().max_spreadsheet_rows,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "SPREADSHEET_PARSE_ERROR", "message": str(exc)},
        ) from exc

    if payload.save_mapping_name:
        db.add(
            SavedSpreadsheetMapping(
                organization_id=ctx.organization_id,
                supplier_id=payload.supplier_id,
                name=payload.save_mapping_name.strip(),
                doc_type=payload.doc_type.upper(),
                sheet_name=payload.sheet_name,
                header_row=payload.header_row,
                column_map_json=backend_map,
            )
        )

    combined = _combine_spreadsheet_docs(docs, payload.doc_type.upper())
    sf.detected_doc_type = payload.doc_type.upper()
    sf.status = "EXTRACTED"
    materialize_document_records(
        db,
        ctx.organization_id,
        sf,
        combined,
        actor_user_id=ctx.user_id,
        actor_label=ctx.full_name,
        commit=True,
    )
    db.refresh(sf)
    return _sf_to_out(sf)


@router.get("/files/{file_id}/extraction")
def get_file_extraction(
    file_id: str,
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == file_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Source file not found."})

    ev = db.scalar(
        select(ExtractionVersion)
        .where(
            ExtractionVersion.source_file_id == sf.id,
            ExtractionVersion.organization_id == ctx.organization_id,
            ExtractionVersion.is_current.is_(True),
        )
        .order_by(ExtractionVersion.version_number.desc())
    )
    hdr = db.scalar(
        select(DocumentHeader)
        .options(selectinload(DocumentHeader.lines))
        .where(
            DocumentHeader.source_file_id == sf.id,
            DocumentHeader.organization_id == ctx.organization_id,
        )
        .order_by(DocumentHeader.created_at.desc())
    )

    payload_json = ev.extracted_payload_json if ev else {}
    lines_out = []
    if hdr and hdr.lines:
        for dl in sorted(hdr.lines, key=lambda x: x.line_number):
            lines_out.append(
                {
                    "line_number": dl.line_number,
                    "sku_raw": dl.sku_raw,
                    "description_raw": dl.description_raw,
                    "quantity": str(dl.quantity) if dl.quantity is not None else None,
                    "unit_raw": dl.unit_raw,
                    "unit_price": str(dl.unit_price) if dl.unit_price is not None else None,
                    "discount_amount": str(dl.discount_amount) if dl.discount_amount is not None else None,
                    "tax_amount": str(dl.tax_amount) if dl.tax_amount is not None else None,
                    "line_total": str(dl.line_total) if dl.line_total is not None else None,
                    "source_page": dl.source_page,
                    "source_row": dl.source_row,
                    "source_sheet": dl.source_sheet,
                    "source_bbox_json": dl.source_bbox_json,
                    "confidence": float(dl.confidence) if dl.confidence is not None else None,
                    "needs_confirmation": dl.needs_confirmation,
                }
            )
    else:
        lines_out = list(payload_json.get("lines") or [])

    return {
        "source_file": _sf_to_out(sf).model_dump(),
        "version_number": ev.version_number if ev else 1,
        "header": {
            "doc_type": (hdr.doc_type if hdr else payload_json.get("doc_type")) or sf.detected_doc_type or sf.declared_doc_type,
            "raw_supplier_name": hdr.raw_supplier_name if hdr else payload_json.get("raw_supplier_name"),
            "raw_gstin": hdr.raw_gstin if hdr else payload_json.get("raw_gstin"),
            "doc_number_raw": hdr.doc_number_raw if hdr else payload_json.get("doc_number_raw"),
            "doc_date_raw": hdr.doc_date_raw if hdr else payload_json.get("doc_date_raw"),
            "doc_date_iso": hdr.doc_date.isoformat() if hdr and hdr.doc_date else payload_json.get("doc_date_iso"),
            "po_reference_raw": hdr.po_reference_raw if hdr else payload_json.get("po_reference_raw"),
            "currency": (hdr.currency if hdr else payload_json.get("currency")) or "INR",
            "subtotal": str(hdr.subtotal) if hdr and hdr.subtotal is not None else payload_json.get("subtotal"),
            "discount_amount": str(hdr.discount_amount) if hdr and hdr.discount_amount is not None else payload_json.get("discount_amount"),
            "cgst_amount": str(hdr.cgst_amount) if hdr and hdr.cgst_amount is not None else payload_json.get("cgst_amount"),
            "sgst_amount": str(hdr.sgst_amount) if hdr and hdr.sgst_amount is not None else payload_json.get("sgst_amount"),
            "igst_amount": str(hdr.igst_amount) if hdr and hdr.igst_amount is not None else payload_json.get("igst_amount"),
            "other_charges": str(hdr.other_charges) if hdr and hdr.other_charges is not None else payload_json.get("other_charges"),
            "stated_tax_total": str(hdr.stated_tax_total) if hdr and hdr.stated_tax_total is not None else payload_json.get("stated_tax_total"),
            "grand_total": str(hdr.grand_total) if hdr and hdr.grand_total is not None else payload_json.get("grand_total"),
            "weak_ocr": hdr.weak_ocr if hdr else bool(payload_json.get("weak_ocr", False)),
        },
        "lines": lines_out,
    }


@router.put("/files/{file_id}/extraction")
def update_file_extraction(
    file_id: str,
    payload: ExtractionEditRequest,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == file_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Source file not found."})

    prev_ev = db.scalar(
        select(ExtractionVersion)
        .where(
            ExtractionVersion.source_file_id == sf.id,
            ExtractionVersion.is_current.is_(True),
        )
        .order_by(ExtractionVersion.version_number.desc())
    )
    prev_payload = dict(prev_ev.extracted_payload_json) if prev_ev else {}
    next_ver_num = (prev_ev.version_number + 1) if prev_ev else 1

    if prev_ev:
        db.execute(
            update(ExtractionVersion)
            .where(ExtractionVersion.source_file_id == sf.id, ExtractionVersion.is_current.is_(True))
            .values(is_current=False)
        )

    new_payload: dict[str, Any] = {
        **prev_payload,
        "doc_type": payload.doc_type or prev_payload.get("doc_type") or sf.detected_doc_type or "INVOICE",
        "raw_supplier_name": payload.raw_supplier_name,
        "raw_gstin": payload.raw_gstin,
        "doc_number_raw": payload.doc_number_raw,
        "doc_date_raw": payload.doc_date_raw,
        "doc_date_iso": payload.doc_date_iso.isoformat() if payload.doc_date_iso else None,
        "po_reference_raw": payload.po_reference_raw,
        "currency": (payload.currency or "INR").upper(),
        "subtotal": str(payload.subtotal) if payload.subtotal is not None else None,
        "discount_amount": str(payload.discount_amount) if payload.discount_amount is not None else None,
        "cgst_amount": str(payload.cgst_amount) if payload.cgst_amount is not None else None,
        "sgst_amount": str(payload.sgst_amount) if payload.sgst_amount is not None else None,
        "igst_amount": str(payload.igst_amount) if payload.igst_amount is not None else None,
        "other_charges": str(payload.other_charges) if payload.other_charges is not None else None,
        "stated_tax_total": str(payload.stated_tax_total) if payload.stated_tax_total is not None else None,
        "grand_total": str(payload.grand_total) if payload.grand_total is not None else None,
        "weak_ocr_confirmed": payload.weak_ocr_confirmed,
        "weak_ocr": False if payload.weak_ocr_confirmed else bool(prev_payload.get("weak_ocr", False)),
        "edit_reason": payload.edit_reason,
        "lines": [
            {
                "line_number": ln.line_number,
                "sku_raw": ln.sku_raw,
                "description_raw": ln.description_raw,
                "quantity": str(ln.quantity) if ln.quantity is not None else None,
                "unit_raw": ln.unit_raw,
                "unit_price": str(ln.unit_price) if ln.unit_price is not None else None,
                "discount_amount": str(ln.discount_amount) if ln.discount_amount is not None else None,
                "tax_amount": str(ln.tax_amount) if ln.tax_amount is not None else None,
                "line_total": str(ln.line_total) if ln.line_total is not None else None,
                "source_page": ln.source_page,
                "source_row": ln.source_row,
                "source_sheet": ln.source_sheet,
                "source_bbox_json": ln.source_bbox_json,
                "confidence": ln.confidence,
                "needs_confirmation": False if payload.weak_ocr_confirmed else ln.needs_confirmation,
            }
            for ln in payload.lines
        ],
    }

    new_ev = ExtractionVersion(
        organization_id=ctx.organization_id,
        source_file_id=sf.id,
        version_number=next_ver_num,
        is_current=True,
        extracted_payload_json=new_payload,
        edited_by_user_id=ctx.user_id,
        edit_reason=payload.edit_reason,
    )
    db.add(new_ev)
    db.flush()

    db.add(
        AuditEvent(
            organization_id=ctx.organization_id,
            entity_type="extraction_version",
            entity_id=sf.id,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            event_type="EXTRACTION_CORRECTED",
            previous_value_json={
                "version_number": prev_ev.version_number if prev_ev else 0,
                "doc_number_raw": prev_payload.get("doc_number_raw"),
                "grand_total": prev_payload.get("grand_total"),
            },
            new_value_json={
                "version_number": next_ver_num,
                "doc_number_raw": new_payload.get("doc_number_raw"),
                "grand_total": new_payload.get("grand_total"),
                "weak_ocr_confirmed": payload.weak_ocr_confirmed,
            },
            reason=payload.edit_reason,
        )
    )

    sf.status = "EXTRACTED"
    materialize_document_records(
        db,
        ctx.organization_id,
        sf,
        new_payload,
        extraction_version=new_ev,
        actor_user_id=ctx.user_id,
        actor_label=ctx.full_name,
        commit=False,
    )

    # Re-run reconciliation for any invoice linked to this source file
    linked_inv_ids = db.scalars(
        select(Invoice.id)
        .join(DocumentHeader, DocumentHeader.id == Invoice.source_header_id)
        .where(
            Invoice.organization_id == ctx.organization_id,
            DocumentHeader.source_file_id == sf.id,
        )
    ).all()
    if linked_inv_ids:
        run_reconciliation(
            db,
            ctx.organization_id,
            invoice_ids=linked_inv_ids,
            actor_user_id=ctx.user_id,
            actor_label=ctx.full_name,
            commit=False,
        )

    db.commit()
    return get_file_extraction(file_id=file_id, ctx=ctx, db=db)


@router.get("/files/{file_id}/content")
def get_file_content(
    file_id: str,
    download: bool = Query(default=False),
    ctx: AuthContext = Depends(get_workspace_context),
    db: Session = Depends(get_db),
) -> Response:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == file_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Source file not found in workspace."})

    content = _read_source_bytes_for_file(sf)
    safe_name = Path(sf.filename).name.replace('"', "")
    disp = "attachment" if download else "inline"
    mime = sf.mime_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    return Response(
        content=content,
        media_type=mime,
        headers={
            "Content-Disposition": f'{disp}; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=60",
        },
    )


@router.delete("/files/{file_id}")
def delete_source_file(
    file_id: str,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    sf = db.scalar(
        select(SourceFile).where(
            SourceFile.id == file_id,
            SourceFile.organization_id == ctx.organization_id,
        )
    )
    if sf is None:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "Source file not found."})

    storage = get_storage_provider()
    if sf.storage_key and not sf.storage_key.startswith("sample_fixture://"):
        try:
            storage.delete_object(sf.storage_key)
        except Exception:
            pass

    db.delete(sf)
    db.commit()
    return {"deleted": True}


@router.post("/batches/{batch_id}/reconcile")
def reconcile_batch(
    batch_id: str,
    payload: ReconcileBatchBody | None = None,
    ctx: AuthContext = Depends(require_write_workspace),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    batch = db.scalar(
        select(ReconciliationBatch).where(
            ReconciliationBatch.id == batch_id,
            ReconciliationBatch.organization_id == ctx.organization_id,
        )
    )
    if batch is None:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "Batch not found."})

    idem_key = (payload.idempotency_key if payload else None) or f"reconcile-{batch.id}-{uuid.uuid4().hex[:8]}"
    existing_job = db.scalar(
        select(ImportJob).where(
            ImportJob.organization_id == ctx.organization_id,
            ImportJob.idempotency_key == idem_key,
        )
    )
    if existing_job and existing_job.status == "COMPLETED":
        return {
            "batch_id": batch.id,
            "job_id": existing_job.id,
            "status": "COMPLETED",
            "processed_invoices": existing_job.processed_files,
        }

    job = existing_job or ImportJob(
        organization_id=ctx.organization_id,
        batch_id=batch.id,
        status="RUNNING",
        total_files=1,
        processed_files=0,
        progress_pct=25,
        step_label="Validating extracted headers and lines",
        idempotency_key=idem_key,
    )
    if existing_job is None:
        db.add(job)
    db.flush()

    batch.status = "PROCESSING"
    run = run_reconciliation(
        db,
        ctx.organization_id,
        batch_id=None,  # Reconcile invoices across workspace/batch with full PO & GRN history!
        actor_user_id=ctx.user_id,
        actor_label=ctx.full_name,
        commit=False,
    )
    batch.status = "COMPLETED"
    batch.updated_at = datetime.now(UTC)
    job.status = "COMPLETED"
    job.progress_pct = 100
    job.step_label = "Reconciliation complete"
    job.processed_files = int(run.summary_json.get("invoices_processed", 0))
    db.commit()

    exceptions_count = (
        db.scalar(
            select(func.count(ExceptionCase.id)).where(
                ExceptionCase.organization_id == ctx.organization_id,
                ExceptionCase.batch_id == batch.id,
                ExceptionCase.status.notin_(["MATCHED", "RESOLVED_OVERRIDE"]),
            )
        )
        or 0
    )

    return {
        "batch_id": batch.id,
        "job_id": job.id,
        "match_run_id": run.id,
        "status": "COMPLETED",
        "processed_invoices": run.summary_json.get("invoices_processed", 0),
        "exceptions_count": exceptions_count,
        "matched_count": run.summary_json.get("matched_count", 0),
        "summary": run.summary_json,
    }

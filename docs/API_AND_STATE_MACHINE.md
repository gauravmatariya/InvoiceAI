# InvoiceAI — API Reference & Exception State Machine

## Authentication & Tenant Isolation
- **Authenticated workspaces:** `Authorization: Bearer <jwt>` + `X-Organization-Id: <org_uuid>`. JWT signature, `iss`, `aud`, and `exp` are verified server-side (`backend/app/auth.py`). Every DB transaction sets PostgreSQL RLS (`app.current_org_id`) and enforces `organization_id` at the service layer.
- **Sample workspace:** `X-Sample-Session: <session_uuid>` issued by `POST /api/sample/session`. Strictly isolated to `organizations.is_sample = true` and `sample_session_id = <session_uuid>`. Never accesses private tenant records.
- **Error envelope:** All API errors return JSON:
  ```json
  { "detail": { "code": "ERROR_CODE", "message": "Human-readable explanation" } }
  ```

## Core API Endpoints

### Health & Templates
- `GET /api/health` — Returns service status, database connectivity check (`SELECT 1`), active storage backend, and environment.
- `GET /api/templates` — Lists downloadable CSV templates, synthetic test fixtures, and the field dictionary.
- `GET /api/templates/download/{filename}` — Streams a whitelisted CSV template or synthetic fixture file.

### Sample Workspace
- `POST /api/sample/session` — Creates or resumes an isolated visitor sample session seeded through the real extraction and matching engine (`PO-1001`, `PO-1042`, `PO-1004`, `PO-1013`).
- `POST /api/sample/reset` — Deletes and re-seeds only the caller's sample workspace.

### Auth & Workspaces
- `POST /api/auth/register` — Creates user, workspace (`INR` / `Asia/Kolkata`), `ADMIN` membership, and initial strict `TolerancePolicy`.
- `POST /api/auth/login` — Authenticates credentials and returns Bearer token + workspaces.
- `POST /api/auth/logout` — Clears session cookie.
- `GET /api/auth/me` — Returns current user and workspace memberships.
- `POST /api/auth/workspaces` — Creates an additional isolated workspace.

### Import, Validation & Job Status
- `GET /api/batches` — Lists workspace batches with file counts (`accepted`, `duplicate`, `incomplete`, `rejected`) and source files.
- `POST /api/batches` — Creates a new batch pinned to the active tolerance policy.
- `POST /api/batches/{batch_id}/upload` — Multipart upload (`max 4 MB` per file directly, `max 20` files/batch). Validates size, SHA-256 checksum, magic bytes, ZIP decompression cap (`30 MB`), macro rejection, and PDF page limit (`25 pages`). Corrupt files are marked `REJECTED` individually without failing valid files in the batch.
- `POST /api/batches/{batch_id}/signed-upload/init` & `POST /api/batches/{batch_id}/signed-upload/complete` — Direct signed object storage upload path (up to `15 MB` when cloud storage is enabled) with server-side ownership, size, SHA-256, and magic-byte verification on completion.
- `POST /api/files/{file_id}/ocr` — Attaches browser-computed `pdfjs-dist` + `tesseract.js` OCR page/word payloads with real normalized coordinates (`0..1`) and confidence flags.
- `GET /api/files/{file_id}/spreadsheet-preview` — Inspects XLSX/CSV sheets, header rows, preview rows (preserving leading zeros), and formula/date/decimal warnings.
- `POST /api/files/{file_id}/spreadsheet-map` — Applies column mapping (and optionally saves reusable vendor template) to extract structured records.

### Extraction Correction & Authorised Source Viewing
- `GET /api/files/{file_id}/extraction` — Returns current `ExtractionVersion` header and line items.
- `PUT /api/files/{file_id}/extraction` — Saves a new immutable `ExtractionVersion` with mandatory `edit_reason`, logs `AuditEvent`, re-materializes domain records, marks overridden downstream cases `STALE`, and re-runs reconciliation for linked invoices.
- `GET /api/files/{file_id}/content` — Streams authorised source file bytes (`X-Content-Type-Options: nosniff`). Returns `410 Gone` if purged by retention policy, or `404` if unauthorized/missing.
- `DELETE /api/files/{file_id}` — Deletes source file object and DB record.

### Reconciliation, Exceptions & Decisions
- `POST /api/batches/{batch_id}/reconcile` — Executes transactional idempotent `ImportJob` + `MatchRun` using `Decimal` arithmetic and capacity locking.
- `GET /api/overview` — Returns derived KPIs (`unique_invoices_processed`, `invoices_needing_review`, `confirmed_matched_invoices`, `human_override_invoices`, `known_amount_under_review`, `unknown_exposure_count`, `reason_breakdown`).
- `GET /api/cases` — Filterable, searchable, paginated exception queue sorted by unresolved status, severity, and known exposure.
- `GET /api/cases/{case_id}` — Full case detail, line variances, AI SKU suggestions, Invoice/PO/GRN source pointers, decision timeline, and audit trail.
- `POST /api/cases/{case_id}/action` — Applies `ASSIGN`, `HOLD`, `REQUEST_CLARIFICATION`, `RESOLVE_OVERRIDE` (requires written reason), or `REOPEN` with optimistic concurrency (`expected_version` -> `409 Conflict` on stale edits).
- `POST /api/cases/{case_id}/attach-receipt` — Records a new GRN receipt event (e.g. remaining 20 units on `PO-1042`) and immediately re-runs reconciliation.
- `POST /api/cases/{case_id}/rerun` — Recomputes deterministic match without double-allocating prior quantities.

### Reports, Suppliers & Settings
- `GET /api/reports/export.csv` — Streams filtered CSV report with reporting scope metadata, exact decimal strings, source pointers, and formula-injection neutralization.
- `GET /api/reports/summary` — Returns structured summary JSON for Print-to-PDF reporting.
- `GET/POST /api/suppliers`, `GET/POST /api/aliases`, `DELETE /api/aliases/{alias_id}` — Manage vendors and approved SKU/unit-conversion aliases.
- `GET /api/settings`, `PUT /api/settings/policy`, `PUT /api/settings/workspace`, `POST /api/settings/members`, `POST /api/settings/retention/purge` — Policy versioning, membership, privacy disclosure, and object + record deletion.

## Exception Case State Machine

```mermaid
stateDiagram-v2
    [*] --> MATCHED : All lines verified within policy tolerance
    [*] --> NEEDS_REVIEW : Quantity, price, tax, OCR, unit, or PO discrepancy
    [*] --> DUPLICATE : Confirmed file or business duplicate

    NEEDS_REVIEW --> IN_REVIEW : ASSIGN reviewer
    NEEDS_REVIEW --> ON_HOLD : HOLD / REQUEST_CLARIFICATION
    IN_REVIEW --> ON_HOLD : HOLD / REQUEST_CLARIFICATION
    IN_REVIEW --> RESOLVED_OVERRIDE : RESOLVE_OVERRIDE (with written reason)
    NEEDS_REVIEW --> RESOLVED_OVERRIDE : RESOLVE_OVERRIDE (with written reason)
    ON_HOLD --> RESOLVED_OVERRIDE : RESOLVE_OVERRIDE (with written reason)

    NEEDS_REVIEW --> MATCHED : RERUN / ATTACH_RECEIPT resolves discrepancy
    IN_REVIEW --> MATCHED : RERUN / ATTACH_RECEIPT resolves discrepancy
    ON_HOLD --> MATCHED : RERUN / ATTACH_RECEIPT resolves discrepancy

    RESOLVED_OVERRIDE --> STALE : New PO / GRN / Extraction edit / Policy change
    STALE --> NEEDS_REVIEW : REOPEN
    STALE --> MATCHED : RERUN resolves cleanly
    RESOLVED_OVERRIDE --> NEEDS_REVIEW : REOPEN
    MATCHED --> NEEDS_REVIEW : REOPEN
```

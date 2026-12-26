# InvoiceAI — Invoice Exception Desk

> **B2B Three-Way AP Reconciliation Workbench (PO × GRN × Supplier Invoice)** for Indian finance and accounts-payable teams. Default currency `INR` with `en-IN` grouping (`₹1,25,000.00`), UTC (`TIMESTAMPTZ`) storage, and `Asia/Kolkata` (IST) display.

## Deployment & Repository Links

- **GitHub Repository:** [https://github.com/gauravmatariya/InvoiceAI](https://github.com/gauravmatariya/InvoiceAI)
- **Live Vercel Production URL:** [https://invoiceai-desk.vercel.app](https://invoiceai-desk.vercel.app) (`bom1` Fluid Compute + Supabase PostgreSQL + Private Vercel Blob)
- **Release Readiness:** Private pilot ready for supervised testing (all engineering gates verified; not yet backed by real enterprise customer historical logs)
- **Architecture & API Docs:** [`ARCHITECTURE.md`](ARCHITECTURE.md) · [`docs/API_AND_STATE_MACHINE.md`](docs/API_AND_STATE_MACHINE.md) · [`BUILD_STATUS.md`](BUILD_STATUS.md)

---

## 1. Product Boundaries & Capabilities

InvoiceAI provides **deterministic three-way matching evidence, human review controls, and audit-ready exception exports**.

### What It Does
- **Isolated Visitor Sample Workspace:** Instant interactive session (`X-Sample-Session`) pre-seeded through the real extraction and matching engine (`PO-1001`, `PO-1042`, `PO-1004`, `PO-1013`), resettable anytime without polluting any customer workspace.
- **Multi-Tenant Private Workspaces:** Authenticated organizations (`Bearer` JWT + `X-Organization-Id`) backed by server-side JWT signature/issuer/audience/expiry validation and PostgreSQL Row-Level Security (`app.current_org_id`).
- **Real Document Parsing (Permissive Licenses Only — Zero AGPL):**
  - **Digital PDFs:** `pdfplumber` + `pypdf` extract structured header/line text, tables, and real normalized `0..1` word bounding boxes per page.
  - **Scanned PDFs & Images (`PNG` / `JPEG` / `WEBP`):** Client-side `pdfjs-dist` rendering + `tesseract.js` OCR worker with per-page progress, `AbortController` cancellation, word bounding boxes, and weak-OCR flagging.
  - **Spreadsheets (`CSV` / `XLSX`):** Safe read-only parser (`openpyxl`, zero formula evaluation) with interactive sheet selector, header-row picker, column mapper, reusable vendor templates, date/decimal warnings, and strict leading-zero preservation (e.g., `0042`, `00091`).
- **Editable Versioned Extractions:** Manual corrections create immutable `ExtractionVersion` records with mandatory reasons, full `AuditEvent` logging, automatic stale invalidation on downstream overrides, and re-reconciliation.
- **Deterministic Three-Way Engine (`Decimal` Arithmetic):** Checks exact byte duplicates, business duplicates (`supplier + doc_type + normalized invoice no + FY`), partial deliveries, missing GRNs, over-billed PO/receipt capacity, price variances, GST tax arithmetic, unknown pack-unit conversions, and supplier conflicts.
- **Pure-Python SKU Candidate Ranker:** Sublinear TF-IDF character n-gram (`3..5`) + token ranker with hard-negative dimension/grade/unit gating proposing top-3 PO line matches.
- **Split Evidence Desk & Reports:** Side-by-side `Invoice` / `PO` / `GRN` viewer with highlighted field bounding boxes, optimistic concurrency locking (`409 Conflict` on stale saves), formula-safe CSV streaming exports, and Print-to-PDF summary reports.

### What It Explicitly Never Does
- Never initiates bank payments or vendor disbursements.
- Never pushes entries directly into an ERP or accounting ledger.
- Never files GST/tax returns or sends outbound emails to suppliers.
- Never executes spreadsheet macros or Excel formulas.

---

## 2. System Architecture & Data Flow

```mermaid
flowchart TD
    UI["React 19 + TypeScript SPA (frontend/)"] -->|"Static CDN + SPA Rewrites"| VERCEL["Vercel Edge / CDN"]
    UI -->|"Client OCR: pdfjs-dist + tesseract.js"| UI
    UI -->|"/api/* JSON + Multipart"| API["FastAPI on Vercel Fluid Compute (api/index.py)"]
    API --> AUTH["JWT + Membership + RLS Context Guard"]
    API --> EXTRACT["Validators, PDF/XLSX Parsers & TF-IDF SKU Ranker"]
    API --> ENGINE["Deterministic Decimal Engine (backend/app/engine/)"]
    AUTH --> PG["PostgreSQL + RLS Policies (alembic/)"]
    ENGINE --> PG
    API --> STORE["Private Object Storage (Supabase / Vercel Blob; Local in dev/test only)"]
```

### Reconciliation Pipeline

```mermaid
flowchart LR
    UP["1. Upload / Map (Size, SHA-256, Magic Bytes, Zip Bomb Guard)"] --> EX["2. Extract + Normalize (Versioned Extraction + Normalized BBox)"]
    EX --> DUP["3. Duplicate Check (File SHA-256 & Business Key per FY)"]
    DUP --> LINK["4. Supplier, PO, Line & Alias Resolution"]
    LINK --> ALLOC["5. Receipt Aggregation & Capacity Allocation"]
    ALLOC --> CASE["6. Exception Case State Machine + Audit Trail"]
```

---

## 3. Supported Formats & Operational Limits

| Control | Enforced Limit | Notes |
| --- | --- | --- |
| Accepted formats | `PDF`, `CSV`, `XLSX`, `PNG`, `JPEG`, `WEBP` | Encrypted/password PDFs and macro workbooks rejected cleanly |
| Direct upload size | `4 MB` (`4,194,304` bytes) per request | Fits cleanly within Vercel's `4.5 MB` serverless body cap |
| Signed cloud upload | `15 MB` (`15,728,640` bytes) per file | Verified server-side for ownership, size, SHA-256, and magic bytes |
| Batch size | Max `20` files per batch | Corrupted files are marked `REJECTED` individually without aborting valid files |
| PDF pages / Sheet rows | Max `25` PDF pages; max `5,000` spreadsheet rows | XLSX ZIP decompression capped (`30 MB`) to prevent decompression bombs |
| Default tolerances | `0%` qty, `0%` rate, `₹0.00` rounding (`HALF_UP`) | Strict audit-first defaults; configurable with versioned `TolerancePolicy` |

---

## 4. Database Schema Overview

Defined in SQLAlchemy (`backend/app/models.py`) and managed via Alembic (`alembic/versions/0001_initial_schema.py`, `0002_postgres_rls.py`):

- **Identity & Tenancy:** `organizations`, `users`, `memberships`
- **Master & Policy Config:** `suppliers`, `vendor_aliases`, `saved_spreadsheet_mappings`, `tolerance_policies`
- **Ingestion & Evidence:** `reconciliation_batches`, `source_files`, `extraction_versions`, `document_headers`, `document_lines`
- **Normalized Ledger Entities:** `purchase_orders`, `purchase_order_lines`, `receipt_events`, `invoices`
- **Reconciliation & Audit:** `import_jobs`, `match_runs`, `allocations`, `exception_cases`, `decisions`, `audit_events`

All 20 organization-scoped tables enforce PostgreSQL Row-Level Security (`tenant_isolation_*` policies keyed by `app.current_org_id`) alongside explicit service-layer `organization_id` filters. Monetary quantities and amounts use `NUMERIC(18, 4)` in SQL and `Decimal` in Python.

---

## 5. Matching Math & Exception State Machine

### Known vs. Unknown Exposure Formula
For each billed invoice line, using `Decimal` arithmetic (`backend/app/engine/matcher.py`):

- `available_qty = max(0, min(remaining_po_qty, remaining_accepted_receipt_qty))`
- `unsupported_qty = max(0, billed_qty - available_qty)`
- `supported_qty = billed_qty - unsupported_qty`
- `qty_exposure = unsupported_qty * billed_rate`
- `rate_exposure = max(0, billed_rate - expected_rate) * supported_qty`
- `total_known_exposure = qty_exposure + rate_exposure`

Favourable lower rates (`expected_rate - billed_rate`) are reported separately and never silently mask missing quantities. Conditions where true monetary risk cannot be verified (missing PO, currency mismatch, ambiguous unit conversion, missing required line/header amount) set `exposure_unknown = true` so KPIs show known rupee exposure alongside the unknown-exposure case count.

### Case Lifecycle
`MATCHED` · `NEEDS_REVIEW` · `IN_REVIEW` · `ON_HOLD` · `RESOLVED_OVERRIDE` (requires written justification) · `STALE` (invalidated automatically when source extractions, GRN receipts, or tolerance policies change). Case actions enforce optimistic concurrency (`expected_version` -> `409 Conflict`).

---

## 6. Golden Fixtures & Synthetic SKU Benchmark

### Sample Templates & Golden Inputs
- **Templates (`fixtures/templates/`):** `template_purchase_orders.csv`, `template_grn_receipts.csv`, `template_supplier_invoices.csv`
- **Golden Inputs (`fixtures/files/` & `fixtures/expected_results.json`):** `01_clean_*_1001`, `02_po_1042` / `02_inv_1042` / `02_grn_1042_part1` / `03_grn_1042_part2`, `04_price_mismatch_inv`, `07_replay_inv_1042_reexport`, `08_vendor_a_inv` / `08_vendor_b_inv`, `13_tax_arithmetic_inv`, `14_weak_scan` (`.pdf` + `.png`), `edge_po_and_grn_workbook.xlsx`, `edge_empty.pdf`, `edge_fake_pdf.pdf`.

### SKU Candidate Ranker Benchmark (Synthetic Held-Out Dataset)
Evaluated via `python scripts/benchmark_sku_ranker.py` (`fixtures/sku_benchmark_report.json`) on Python `3.12.10` (`Windows-11-10.0.26200-SP0`, `AMD64`, 12 CPUs) using **72 synthetic invoice line queries** against **42 catalog SKUs**, including **58 hard-negative attribute conflict queries** (`8 mm` vs `10 mm`, `SS 304` vs `SS 316`, `boxes` vs `pieces`):

| Ranker | Top-1 Accuracy | Top-3 Accuracy | MRR | Hard-Negative Pass Rate | Avg Latency |
| --- | --- | --- | --- | --- | --- |
| Exact Match Baseline | `0.0833` | `0.0833` | `0.0833` | `0.0000` | `0.045 ms/query` |
| Fuzzy (`difflib`) Baseline | `0.9167` | `0.9861` | `0.9468` | `0.8966` | `3.777 ms/query` |
| **`CharNgramTfIdfRanker` (Ours)** | **`1.0000`** | **`1.0000`** | **`1.0000`** | **`1.0000`** | **`1.246 ms/query`** |

> **Important Honesty Note:** The benchmark above measures **synthetic** held-out queries designed to test noisy descriptions, abbreviations, and attribute conflicts. It is **not** production invoice accuracy telemetry; real customer accuracy depends on scanned document quality, vendor format diversity, and maintained PO catalogs.

---

## 7. Privacy, Retention & Security Controls

- **Zero-Trust Auth Checks:** JWT signatures, `iss`, `aud`, and `exp` verified server-side; PBKDF2-SHA256 workspace password hashing; strict segregation between `X-Sample-Session` visitor data and private tenant organizations.
- **Retention Deletion:** `DELETE /api/files/{file_id}` and `POST /api/settings/retention/purge` delete stored file objects and database references (`GET /api/files/{file_id}/content` subsequently returns `410 Gone`).
- **Download & Export Hardening:** File streaming sets `X-Content-Type-Options: nosniff`; CSV exports neutralize cells beginning with `=`, `+`, `-`, `@`, `\t`, or `\r` to defend against Excel/Sheets formula injection.
- **No Unrequested Cloud AI:** Zero LLM API key is required; optional explanations default to `ENABLE_OPTIONAL_LLM_EXPLANATIONS=false`.

---

## 8. Local Setup & Verification Commands

### Prerequisites
- Python `3.12+`
- Node.js `20+` / npm

### 1. Backend & Database Setup
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
alembic upgrade head
uvicorn backend.app.main:app --reload --port 8000
```

### 2. Frontend Setup
```powershell
cd frontend
npm install
npm run dev
```
Vite serves at `http://localhost:5173` and proxies `/api/*` to `http://127.0.0.1:8000`.

### 3. Automated Test, Lint, Typecheck & Build Commands
```powershell
# Backend quality & tests (from repo root)
ruff check backend scripts tests alembic
mypy backend scripts
pytest -v
python scripts/benchmark_sku_ranker.py

# Frontend tests & production build (from frontend/)
npm test
npm run build

# End-to-end & responsive Playwright suite (360 / 390 / 768 / 1366 / 1440 px)
python tests/e2e/run_playwright_qa.py
```

---

## 9. Deployment & Troubleshooting

### Live Deployment Topology (`invoiceai-desk`)
1. **PostgreSQL + RLS:** Managed Supabase Postgres (`invoiceai-db`, Mumbai `bom1`) migrated via `alembic upgrade head` (`23` public tables, `20` tenant-isolated RLS tables & policies).
2. **Private Object Storage:** Private Vercel Blob store (`invoiceai-docs`, `sin1`, `--access private`) accessed exclusively via authorized FastAPI endpoints (`X-Content-Type-Options: nosniff`).
3. **Fluid Compute Runtime:** Python 3.12 FastAPI serverless entrypoint (`api/index.py`, co-located in `bom1`) + CDN React SPA (`frontend/dist`).
4. **Deploying Updates:** Commit clean changes, run backend/frontend verification suites, push `main`, and promote via `vercel deploy --prod`.

### Troubleshooting
- **OCR slow or pending on large scans:** Client OCR renders via `pdfjs-dist` + `tesseract.js` in the browser; keep scans under `25` pages and use `Cancel OCR` anytime.
- **`409 Conflict` when saving a case action:** Another session or background rerun incremented the case `version`; reload the case detail to review the latest decision timeline before resubmitting.
- **`410 Gone` opening a document:** The source file object was purged under retention deletion (`settings -> Retention` or `DELETE /api/files/{id}`), while ledger audit history remains intact.
- **CSV opening strips leading zeros (`0042` -> `42`):** InvoiceAI stores SKU codes as text strings internally and preserves leading zeros in XLSX/CSV imports; if opening exports in Excel, use Data -> From Text/CSV rather than double-clicking `.csv`.

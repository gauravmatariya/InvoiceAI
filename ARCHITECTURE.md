# InvoiceAI — Architecture & Engineering Specification

## 1. Product & Engineering Boundaries
- **Workspace root:** `C:\Users\gaura\Desktop\InvoiceAI` (isolated Git repo and Vercel project `invoiceai-desk`, separate from all unrelated repositories).
- **Target audience:** Indian B2B finance & AP teams (distributors, manufacturers, accounting firms). Default currency `INR`, Indian number grouping (`en-IN`, e.g. `₹1,25,000.00`), UTC storage (`TIMESTAMPTZ`), and `Asia/Kolkata` display by default.
- **Safety & compliance boundaries:** Provides deterministic reconciliation evidence and human review controls. Never initiates payments, writes to an ERP, files taxes, sends external supplier emails, or executes spreadsheet macros/formulas.

## 2. System Topology (Single Vercel Project)
- **Frontend (`frontend/`):** React 19 + TypeScript (strict mode) + Vite + TanStack Query + Lucide icons + self-hosted `@fontsource/inter` (or local Inter font files). Built into `frontend/dist` and served directly via Vercel CDN with SPA deep-link fallback to `index.html`.
- **Backend (`api/` + `backend/`):** Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2.x + Alembic, exposed under `/api/*` via `api/index.py` on Vercel Fluid Compute (300s default timeout, 500 MB standard Python bundle).
- **Database:** PostgreSQL (`NUMERIC(18, 4)` for quantities/rates/amounts; `Decimal` in Python; JSON strings for exact decimal serialization). Supports managed Postgres (Supabase/Neon) in production and SQLite/PostgreSQL in local tests where configured, with PostgreSQL RLS policies in migrations when deployed on PostgreSQL/Supabase.
- **Authentication & Multi-Tenancy:**
  - Public sample workspace (`/sample/*` or `/api/sample/*`) isolated per browser session token (`X-Sample-Session` / `HttpOnly` signed session cookie), resettable anytime, completely segregated from authenticated tenant workspaces.
  - Private workspaces require verified authentication (`Bearer` JWT validated server-side for signature, issuer, expiry, and audience — Supabase JWT/JWKS when Supabase Auth is configured, or HMAC/EdDSA signed workspace session JWTs with Argon2/PBKDF2-SHA256 password hashing). Every authenticated request resolves `(user_id, organization_id, role)` from `memberships` and applies PostgreSQL RLS context (`SET LOCAL app.current_org_id`) plus explicit service-layer `organization_id` filtering.
- **File Storage & Upload Limits:**
  - Validated limits published in UI and API: max **4 MB** direct multipart upload per request (respecting Vercel Function 4.5 MB body cap) or direct signed upload into private cloud storage up to **15 MB** per file (max 20 files / 50 MB per batch).
  - Server-side validation on upload completion: ownership check, file size, SHA-256 checksum, magic-byte file signature (`%PDF`, ZIP/XLSX `PK\x03\x04` with decompression bomb guard, PNG/JPEG/WEBP, UTF-8/CP1252 CSV), and encrypted/password-protected PDF rejection with clear error message.
  - Local disk `.local_storage/` is permitted ONLY in `development`/`test` environments, never in production serverless deployments.

## 3. Document Extraction & AI Layer (Permissive Licenses Only)
- **No AGPL dependencies:** Avoids PyMuPDF (`fitz`). Uses `pypdf` (BSD-3-Clause), `pdfplumber` + `pdfminer.six` (MIT), `openpyxl` (MIT), `pillow` (HPND/MIT-CMU).
- **Text PDFs:** Python `pdfplumber` extracts word bounding boxes (normalized `0..1`), page dimensions, tables, and structured header/line fields with explicit page + coordinate pointers.
- **Scanned PDFs & Images:** Lazy client-side `pdfjs-dist` (Apache-2.0) page rendering + `tesseract.js` (Apache-2.0) OCR worker with per-page progress and `AbortController` cancellation, sending real word boxes and confidence scores to the backend; server-side fallback uses bounded Python image checks and flags `needs_ocr` if browser OCR has not been run yet.
- **Spreadsheets (CSV/XLSX):** Safe read-only parser (no formula evaluation, formula-injection neutralisation on CSV export), interactive sheet selector, header row selector, column mapping UI with saved vendor mapping templates, preview of date/decimal/unit warnings, and strict leading-zero preservation (`dtype=str` / text-cell preservation).
- **AI Contribution (TF-IDF Char N-gram SKU Ranker):** Pure-Python/NumPy sublinear TF-IDF character n-gram (`3..5` char + token + attribute compatibility penalties for dimensions/grades/units) ranker proposing top-3 vendor SKU -> PO line matches, benchmarked reproducibly against Exact Match and Fuzzy (`difflib`) baselines on a held-out dataset including hard negatives (`8 mm` vs `10 mm`, `SS 304` vs `SS 316`, `boxes` vs `pieces`).

## 4. Deterministic Reconciliation Engine (`backend/app/engine/`)
- Pure, DB-independent Python core (`Decimal` arithmetic, zero floats in monetary calculations) + transactional persistence adapter:
  1. **Duplicate Detection:** Exact SHA-256 byte match -> `CONFIRMED_FILE_DUPLICATE`; normalized `(org_id, supplier_id, doc_type, invoice_number_norm, financial_year)` -> `CONFIRMED_BUSINESS_DUPLICATE`; similar amount/date/reference without identity match -> `POSSIBLE_DUPLICATE` (never auto-rejects, never counts twice, never blocks across different suppliers).
  2. **Supplier & PO Linking:** Exact supplier + PO ref; rejects cross-vendor auto-match; flags missing PO, ambiguous PO, or currency mismatch (`UNKNOWN` exposure, manual review).
  3. **Line & Unit Alignment:** Exact SKU -> approved `VendorAlias` -> attribute-gated candidate ranking. Unknown pack conversions (`pieces` vs `cartons` without verified conversion) trigger `UNIT_AMBIGUITY` with `exposure_unknown = True` (never guesses).
  4. **Receipt Aggregation & Idempotent Capacity Allocation:** Aggregates `ACCEPTED` minus `RETURNED`/`REJECTED` receipt events per PO line. Excludes current invoice's prior allocations when recalculating; ignores confirmed duplicates; uses DB unique constraints + `SELECT ... FOR UPDATE` / optimistic version locks to prevent concurrent over-allocation.
  5. **Quantity & Exposure Formula:**
     - `available_qty = max(Decimal("0"), min(remaining_po_qty, remaining_accepted_receipt_qty))`
     - `unsupported_qty = max(Decimal("0"), billed_qty - available_qty)`
     - `supported_qty = billed_qty - unsupported_qty`
     - `qty_exposure = unsupported_qty * billed_rate`
     - `rate_exposure = max(Decimal("0"), billed_rate - expected_rate) * supported_qty`
     - `favourable_rate_diff = max(Decimal("0"), expected_rate - billed_rate) * supported_qty` (reported separately)
     - `total_known_exposure = qty_exposure + rate_exposure` (unique monetary components summed once; never double-counts excess units).
  6. **Tax & Total Verification:** Checks `subtotal + stated_tax + charges - discount == grand_total` within configured rounding tolerance (default `₹0.00`, strict; example `₹0.01` vs `₹0.02`), flags CGST/SGST/IGST mismatches separately without inventing tax rates.

## 5. Exception State Machine
- `MATCHED` — All lines matched within policy tolerance, receipts verified, totals reconciled.
- `NEEDS_REVIEW` — One or more discrepancies (`PARTIAL_DELIVERY`, `MISSING_RECEIPT`, `PRICE_MISMATCH`, `TAX_MISMATCH`, `UNIT_AMBIGUITY`, `AMBIGUOUS_PO`, `WEAK_OCR`, `CONFIRMED_DUPLICATE`, `POSSIBLE_DUPLICATE`, `MISSING_PO`, `CURRENCY_MISMATCH`, `UNSUPPORTED_DOC_TYPE`).
- `IN_REVIEW` — Assigned to a reviewer / actively being inspected.
- `ON_HOLD` — Deferred pending supplier clarification or GRN arrival.
- `RESOLVED_OVERRIDE` — Explicitly cleared by an authorized human with mandatory written reason (distinguished visually from `MATCHED`).
- `STALE` — Prior decision invalidated because a new extraction version, new GRN receipt, or policy change altered match inputs (`reopen` / `rerun` required).
- Optimistic concurrency control via `version` integer on `exception_cases` (409 Conflict returned if stale `expected_version` submitted).

## 6. Verification & Release Plan
- Golden acceptance fixtures (`fixtures/`) covering all 16 table scenarios + edge cases (split PO lines, returns, conflicting supplier names, missing PO, mixed currencies, unsupported credit notes, deleted source files, formula cells, empty PDFs, malformed files, expired session, retry).
- `pytest` unit + integration suite, TF-IDF benchmark (`scripts/benchmark_sku_ranker.py`), `ruff` + `mypy` / `tsc --noEmit`, Vite clean build, Playwright E2E across `360`, `390`, `768`, `1366`, `1440` viewports.
- Fresh GitHub repo under `gauravmatariya` and live Vercel deployment (`invoiceai-desk`) verified end-to-end.

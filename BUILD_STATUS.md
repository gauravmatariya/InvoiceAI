# InvoiceAI — Build Status

Last updated: 2026-12-26 (IST)
Repository root: `C:\Users\gaura\Desktop\Gaurav-Portfolio\InvoiceAI`
Vercel project: `invoiceai-desk` (`prj_u51YuD5bRuSthaV7KJk2Ifls7ycZ`, team `gauravmatariyas-projects`)
GitHub account verified: `gauravmatariya`

## Milestones
- [x] **M1: Boundary & Tool Inspection** — Verified Python 3.12.10, Node v24.19.0, Git 2.55, Vercel CLI 69.10.0 (`gauravmatariya`), GitHub credentials (`gauravmatariya`). Created isolated `InvoiceAI` directory (`C:\Users\gaura\Desktop\Gaurav-Portfolio\InvoiceAI`) and fresh `main` Git repo. Created separate Vercel project `invoiceai-desk`.
- [ ] **M2: Cloud Storage & Database Provisioning** — Vercel project `invoiceai-desk` created & linked. Private storage & managed Postgres provisioning queued after local QA + GitHub push (checking Vercel Blob / Postgres terms acceptance).
- [x] **M3: Shared Schema, Migrations & Golden Fixtures** — 22 SQLAlchemy models, Alembic migrations (`0001_initial_schema`, `0002_postgres_rls` covering all 20 tenant tables), Pydantic schemas, 16 golden scenarios + edge fixtures (`fixtures/expected_results.json`, `fixtures/files/`, `fixtures/templates/`).
- [x] **M4: Deterministic Matching Engine & AI Layer** — `Decimal` three-way matcher + idempotent capacity allocation + normalizer + deduplicator, `pdfplumber`/`pypdf` bbox layout extractor, safe read-only `CSV`/`XLSX` mapper, `CharNgramTfIdfRanker` benchmarked (`n=72`, Top-1/Top-3/HN `1.0000`, `1.1035 ms/query`).
- [x] **M5: FastAPI Backend & React TypeScript UI** — Auth + PostgreSQL RLS context guard, isolated `X-Sample-Session` sample desk (`PO-1042` ready), client `pdfjs-dist` + `tesseract.js` OCR, exception queue, split `Invoice`/`PO`/`GRN` evidence viewer with 409 conflict checks, formula-safe CSV export, Print-to-PDF summary, retention purge, `.github/workflows/ci.yml`, `docs/API_AND_STATE_MACHINE.md`, `README.md`.
- [x] **M6: QA, Security & Responsive Verification** — `pytest` (`40 passed`), `ruff check` + `mypy` clean, `vitest run` (`12 passed`), `tsc -b && vite build` clean, Playwright E2E + responsive audit (`360/390/768/1366/1440` px) passed with zero console errors or horizontal overflow.
- [ ] **M7: GitHub Push & Vercel Production Verification** — In progress: running clean final verification sweep, pushing `main` to `gauravmatariya` on GitHub, provisioning production Postgres + private storage on `invoiceai-desk`, migrating schema + RLS, and verifying live preview/production deploys.

## Active Blockers / Notes
- Supabase Marketplace install requires first-time terms acceptance by Gaurav in the browser (`https://vercel.com/gauravmatariyas-projects/~/integrations/accept-terms/supabase?source=cli`). All local and independent code, tests, and fixtures proceed immediately without blocking.

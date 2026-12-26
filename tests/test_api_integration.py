"""End-to-end FastAPI API integration tests against a freshly migrated database."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from alembic import command
from alembic.config import Config
from backend.app.config import get_settings, normalize_postgres_url
from backend.app.db import reset_db_engine
from backend.app.main import create_app
from backend.app.storage import VercelBlobStorageProvider

ROOT_DIR = Path(__file__).resolve().parents[1]
FIXTURES_FILES = ROOT_DIR / "fixtures" / "files"


@pytest.fixture()
def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_integration.db"
    storage_dir = tmp_path / "storage"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-32-bytes-minimum-123456")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DIRECT_DATABASE_URL", db_url)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(storage_dir))

    get_settings.cache_clear()
    reset_db_engine(db_url)

    alembic_cfg = Config(str(ROOT_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    app = create_app()
    with TestClient(app) as client:
        yield client


def test_health_and_sample_po1042_lifecycle(api_client: TestClient) -> None:
    health = api_client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["database"] == "ok"

    # Start isolated sample session
    s_res = api_client.post("/api/sample/session")
    assert s_res.status_code == 200
    s_data = s_res.json()
    sid = s_data["sample_session_id"]
    sample_headers = {"X-Sample-Session": sid}

    ov = api_client.get("/api/overview", headers=sample_headers)
    assert ov.status_code == 200
    ov_json = ov.json()
    assert ov_json["unique_invoices_processed"] == 4
    assert ov_json["confirmed_matched_invoices"] == 1
    assert ov_json["invoices_needing_review"] == 3
    # 10000 (PO-1042) + 2000 (PO-1004) + 100 (PO-1013) = 12100.00
    assert ov_json["known_amount_under_review"] == "12100.00"

    cases_res = api_client.get("/api/cases", headers=sample_headers)
    assert cases_res.status_code == 200
    items = cases_res.json()["items"]
    po_1042_case = next(c for c in items if c["po_number"] == "PO-1042")
    assert po_1042_case["status"] == "NEEDS_REVIEW"
    assert po_1042_case["known_exposure_amount"] == "10000.00"

    detail_res = api_client.get(f"/api/cases/{po_1042_case['id']}", headers=sample_headers)
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert len(detail["source_files"]) >= 3
    inv_sf = next(sf for sf in detail["source_files"] if sf["filename"] == "02_inv_1042.pdf")
    bin_res = api_client.get(f"/api/files/{inv_sf['id']}/content", headers=sample_headers)
    assert bin_res.status_code == 200
    assert bin_res.content.startswith(b"%PDF-")

    # Attach missing 20-unit receipt to PO-1042
    attach_res = api_client.post(
        f"/api/cases/{po_1042_case['id']}/attach-receipt",
        headers=sample_headers,
        json={
            "grn_number": "GRN-1042-B",
            "po_number": "PO-1042",
            "sku": "BRASS-VALVE-25MM",
            "quantity": "20",
            "unit": "PCS",
            "event_type": "ACCEPTED",
            "expected_version": detail["version"],
        },
    )
    assert attach_res.status_code == 200
    updated_case = attach_res.json()
    assert updated_case["status"] == "MATCHED"
    assert updated_case["known_exposure_amount"] == "0.00"
    assert all(len(sf["sha256_checksum"]) <= 64 for sf in updated_case["source_files"])

    # Rerun twice to confirm idempotency and no double allocation
    for _ in range(2):
        rr = api_client.post(
            f"/api/cases/{po_1042_case['id']}/rerun",
            headers=sample_headers,
            json={},
        )
        assert rr.status_code == 200
        assert rr.json()["status"] == "MATCHED"
        assert rr.json()["known_exposure_amount"] == "0.00"

    # Export CSV
    csv_res = api_client.get("/api/reports/export.csv", headers=sample_headers)
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "PO-1042" in csv_res.text

    # Reset sample session restores partial delivery
    reset_res = api_client.post("/api/sample/reset", headers=sample_headers)
    assert reset_res.status_code == 200
    ov_after = api_client.get("/api/overview", headers=sample_headers).json()
    assert ov_after["known_amount_under_review"] == "12100.00"


def test_auth_upload_edit_concurrency_isolation_and_retention(
    api_client: TestClient, tmp_path: Path
) -> None:
    # Register Workspace A and Workspace B
    reg_a = api_client.post(
        "/api/auth/register",
        json={
            "email": "alice@kiran.in",
            "password": "StrongPassword!1",
            "full_name": "Alice Sharma",
            "workspace_name": "Kiran Distributors",
            "base_currency": "INR",
            "rounding_mode": "HALF_UP",
            "amount_rounding_tolerance": "0.00",
        },
    )
    assert reg_a.status_code == 201
    tok_a = reg_a.json()["access_token"]
    org_a = reg_a.json()["active_organization_id"]
    hdr_a = {"Authorization": f"Bearer {tok_a}", "X-Organization-Id": org_a}

    reg_b = api_client.post(
        "/api/auth/register",
        json={
            "email": "bob@apex.in",
            "password": "StrongPassword!2",
            "full_name": "Bob Verma",
            "workspace_name": "Apex Manufacturing",
        },
    )
    assert reg_b.status_code == 201
    tok_b = reg_b.json()["access_token"]
    org_b = reg_b.json()["active_organization_id"]
    hdr_b = {"Authorization": f"Bearer {tok_b}", "X-Organization-Id": org_b}

    # Expired token returns 401
    expired_tok = jwt.encode(
        {
            "sub": reg_a.json()["user"]["id"],
            "email": "alice@kiran.in",
            "org_id": org_a,
            "iss": "invoiceai",
            "aud": "invoiceai-api",
            "exp": int((datetime.now(UTC) - timedelta(minutes=5)).timestamp()),
        },
        "test-secret-key-32-bytes-minimum-123456",
        algorithm="HS256",
    )
    exp_res = api_client.get("/api/overview", headers={"Authorization": f"Bearer {expired_tok}"})
    assert exp_res.status_code == 401

    # Sample session cannot access Workspace A
    sample_sid = api_client.post("/api/sample/session").json()["sample_session_id"]
    cross_sample = api_client.get(
        "/api/overview",
        headers={"X-Sample-Session": sample_sid, "X-Organization-Id": org_a},
    )
    assert cross_sample.status_code == 403

    # Workspace A creates batch and uploads real files + corrupt file in one batch
    b_res = api_client.post(
        "/api/batches",
        headers=hdr_a,
        json={"title": "Test Upload Batch", "period_label": "FY 2025-26"},
    )
    assert b_res.status_code == 201
    batch_id = b_res.json()["id"]

    # Upload PO-1042, GRN part1, INV-1042, AND corrupt fake PDF
    with (
        (FIXTURES_FILES / "02_po_1042.pdf").open("rb") as f_po,
        (FIXTURES_FILES / "02_grn_1042_part1.csv").open("rb") as f_grn,
        (FIXTURES_FILES / "02_inv_1042.pdf").open("rb") as f_inv,
        (FIXTURES_FILES / "edge_fake_pdf.pdf").open("rb") as f_bad,
    ):
        r1 = api_client.post(
            f"/api/batches/{batch_id}/upload",
            headers=hdr_a,
            data={"declared_doc_type": "PO"},
            files=[("files", ("02_po_1042.pdf", f_po, "application/pdf"))],
        )
        r2 = api_client.post(
            f"/api/batches/{batch_id}/upload",
            headers=hdr_a,
            data={"declared_doc_type": "GRN"},
            files=[("files", ("02_grn_1042_part1.csv", f_grn, "text/csv"))],
        )
        r3 = api_client.post(
            f"/api/batches/{batch_id}/upload",
            headers=hdr_a,
            data={"declared_doc_type": "INVOICE"},
            files=[
                ("files", ("02_inv_1042.pdf", f_inv, "application/pdf")),
                ("files", ("edge_fake_pdf.pdf", f_bad, "application/pdf")),
            ],
        )
    assert r1.status_code == 200 and r1.json()[0]["status"] == "EXTRACTED"
    assert r2.status_code == 200 and r2.json()[0]["status"] == "EXTRACTED"
    assert r3.status_code == 200
    r3_items = {item["filename"]: item for item in r3.json()}
    assert r3_items["02_inv_1042.pdf"]["status"] == "EXTRACTED"
    assert r3_items["edge_fake_pdf.pdf"]["status"] == "REJECTED"

    inv_file_id = r3_items["02_inv_1042.pdf"]["id"]

    # Reconcile batch
    rec_res = api_client.post(f"/api/batches/{batch_id}/reconcile", headers=hdr_a, json={})
    assert rec_res.status_code == 200
    assert rec_res.json()["processed_invoices"] == 1

    cases_a = api_client.get("/api/cases", headers=hdr_a).json()["items"]
    assert len(cases_a) == 1
    case_a = cases_a[0]
    assert case_a["known_exposure_amount"] == "10000.00"

    # Cross-workspace isolation: Workspace B cannot access A's case, file, extraction, or data
    assert api_client.get(f"/api/cases/{case_a['id']}", headers=hdr_b).status_code in (403, 404)
    assert api_client.get(f"/api/files/{inv_file_id}/content", headers=hdr_b).status_code in (403, 404)
    assert api_client.get(f"/api/files/{inv_file_id}/extraction", headers=hdr_b).status_code in (403, 404)
    assert api_client.get("/api/overview", headers=hdr_b).json()["unique_invoices_processed"] == 0

    # Workspace A cannot pass Org B header with Token A
    assert api_client.get(
        "/api/overview",
        headers={"Authorization": f"Bearer {tok_a}", "X-Organization-Id": org_b},
    ).status_code == 403

    # Edit extraction -> creates immutable version 2
    ext_before = api_client.get(f"/api/files/{inv_file_id}/extraction", headers=hdr_a).json()
    assert ext_before["version_number"] == 1
    edit_res = api_client.put(
        f"/api/files/{inv_file_id}/extraction",
        headers=hdr_a,
        json={
            **ext_before["header"],
            "edit_reason": "Verified invoice header against original PDF",
            "weak_ocr_confirmed": True,
            "lines": ext_before["lines"],
        },
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["version_number"] == 2

    # Case optimistic concurrency + Resolve Override -> Stale on new receipt
    case_latest = api_client.get(f"/api/cases/{case_a['id']}", headers=hdr_a).json()
    ver = case_latest["version"]
    resolve_res = api_client.post(
        f"/api/cases/{case_a['id']}/action",
        headers=hdr_a,
        json={
            "action": "RESOLVE_OVERRIDE",
            "expected_version": ver,
            "reason": "Approved pending warehouse GRN entry",
        },
    )
    assert resolve_res.status_code == 200
    assert resolve_res.json()["status"] == "RESOLVED_OVERRIDE"

    # Stale concurrent update using old version -> 409 Conflict
    stale_res = api_client.post(
        f"/api/cases/{case_a['id']}/action",
        headers=hdr_a,
        json={
            "action": "HOLD",
            "expected_version": ver,
            "reason": "Stale hold attempt",
        },
    )
    assert stale_res.status_code == 409

    # Upload formula-like spreadsheet cell & verify neutralization on CSV export
    evil_csv = io.BytesIO(
        b"invoice_number,po_number,supplier_name,sku,quantity,unit,unit_price,grand_total\n"
        b"INV-FORM-1,PO-1042,\"=CMD|'/C calc'!A0\",BRASS-VALVE-25MM,10,PCS,500,5000\n"
    )
    up_evil = api_client.post(
        f"/api/batches/{batch_id}/upload",
        headers=hdr_a,
        data={"declared_doc_type": "INVOICE"},
        files=[("files", ("evil.csv", evil_csv, "text/csv"))],
    )
    assert up_evil.status_code == 200
    evil_file = up_evil.json()[0]
    assert evil_file["status"] == "NEEDS_MAPPING"

    map_res = api_client.post(
        f"/api/files/{evil_file['id']}/spreadsheet-map",
        headers=hdr_a,
        json={
            "sheet_name": "CSV",
            "header_row": 1,
            "doc_type": "INVOICE",
            "column_map": {
                "doc_number": "invoice_number",
                "po_number": "po_number",
                "supplier_name": "supplier_name",
                "sku": "sku",
                "quantity": "quantity",
                "unit": "unit",
                "unit_price": "unit_price",
                "grand_total": "grand_total",
            },
        },
    )
    assert map_res.status_code == 200
    api_client.post(f"/api/batches/{batch_id}/reconcile", headers=hdr_a, json={})

    # Also test CSV formula neutralization directly via export endpoint with formula-injected resolution reason
    cases_now = api_client.get("/api/cases", headers=hdr_a).json()["items"]
    c_form = cases_now[0]
    api_client.post(
        f"/api/cases/{c_form['id']}/action",
        headers=hdr_a,
        json={
            "action": "RESOLVE_OVERRIDE",
            "expected_version": c_form["version"],
            "reason": "=1+1 dangerous note",
        },
    )
    export_txt = api_client.get("/api/reports/export.csv", headers=hdr_a).text
    parsed_rows = list(csv.reader(io.StringIO(export_txt)))
    assert any("'=1+1 dangerous note" in cell for row in parsed_rows for cell in row)

    # Retention purge deletes BOTH stored objects and DB batch records
    storage_dir = tmp_path / "storage"
    assert any(storage_dir.rglob("*"))
    purge_res = api_client.post(
        "/api/settings/retention/purge",
        headers=hdr_a,
        json={"batch_id": batch_id},
    )
    assert purge_res.status_code == 200
    assert purge_res.json()["deleted_objects"] >= 3
    assert purge_res.json()["deleted_batches"] == 1
    assert api_client.get(f"/api/files/{inv_file_id}/content", headers=hdr_a).status_code == 404
    assert not any(p.is_file() for p in storage_dir.rglob("*"))


def test_vercel_blob_storage_provider_v12_private_api() -> None:
    calls: list[tuple[str, str, dict[str, str], bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url), dict(request.headers), request.content))
        if request.method == "PUT":
            return httpx.Response(200, json={"pathname": "org_1/inv.pdf", "url": "https://abc123.private.blob.vercel-storage.com/org_1/inv.pdf"})
        if request.method == "GET":
            return httpx.Response(200, content=b"%PDF-1.4 mock")
        if request.method == "POST" and str(request.url).endswith("/delete"):
            return httpx.Response(200, json={"deleted": 1})
        return httpx.Response(404)

    provider = VercelBlobStorageProvider(
        "vercel_blob_rw_Abc123Store_secretpart",
        transport=httpx.MockTransport(handler),
    )
    provider.put_bytes("/org_1/inv.pdf", b"%PDF-1.4 mock", "application/pdf")
    got = provider.get_bytes("org_1/inv.pdf")
    provider.delete_object("org_1/inv.pdf")

    assert got == b"%PDF-1.4 mock"
    assert len(calls) == 3

    put_method, put_url, put_hdrs, put_body = calls[0]
    assert put_method == "PUT"
    assert put_url == "https://blob.vercel-storage.com?pathname=org_1%2Finv.pdf"
    assert put_hdrs["x-api-version"] == "12"
    assert put_hdrs["x-vercel-blob-access"] == "private"
    assert put_hdrs["x-allow-overwrite"] == "1"
    assert put_hdrs["x-add-random-suffix"] == "0"
    assert put_body == b"%PDF-1.4 mock"

    get_method, get_url, get_hdrs, _ = calls[1]
    assert get_method == "GET"
    assert get_url == "https://abc123store.private.blob.vercel-storage.com/org_1/inv.pdf"
    assert get_hdrs["authorization"] == "Bearer vercel_blob_rw_Abc123Store_secretpart"

    del_method, del_url, _, del_body = calls[2]
    assert del_method == "POST"
    assert del_url == "https://blob.vercel-storage.com/delete"
    assert json.loads(del_body.decode()) == {
        "urls": ["https://abc123store.private.blob.vercel-storage.com/org_1/inv.pdf"]
    }


def test_normalize_postgres_url_strips_supabase_pooler_params() -> None:
    normalized = normalize_postgres_url(
        "postgres://user:pass@aws-1-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require&supa=base-pooler.x"
    )
    assert normalized == (
        "postgresql+psycopg://user:pass@aws-1-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"
    )

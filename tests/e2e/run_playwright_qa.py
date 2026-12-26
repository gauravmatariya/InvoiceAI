"""Full end-to-end Playwright browser & responsive visual QA suite for InvoiceAI."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

from alembic import command
from alembic.config import Config

ROOT_DIR = Path(__file__).resolve().parents[2]
FIXTURES_FILES = ROOT_DIR / "fixtures" / "files"
CHROME_EXE = r"C:\Users\gaura\AppData\Local\ms-playwright\chromium-1234\chrome-win64\chrome.exe"
SCREENSHOT_DIR = Path(
    r"C:\Users\gaura\.gemini\antigravity\brain\fdfe0592-4dd5-45e1-80eb-a8e15a7199c4\scratch\screenshots"
)


def _wait_http(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code < 500:
                return
        except Exception:
            pass
        time.sleep(0.4)
    raise TimeoutError(f"Timed out waiting for {url}")


def _assert_no_horizontal_overflow(page, label: str) -> None:
    metrics = page.evaluate(
        "() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })"
    )
    assert metrics["sw"] <= metrics["iw"] + 1, (
        f"Horizontal overflow at {label}: scrollWidth={metrics['sw']} > innerWidth={metrics['iw']}"
    )


def _run_browser_checks(page, base_url: str, console_errors: list[str], page_errors: list[str]) -> None:
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text)
        if msg.type == "error"
        and "Failed to load resource: the server responded with a status of 403" not in msg.text
        and "Failed to load resource: the server responded with a status of 404" not in msg.text
        else None,
    )

    # 1. Landing Page @ 1440px & 360px
    page.goto(base_url, wait_until="networkidle")
    assert page.get_by_role("heading", name="Catch invoice errors before payment.").is_visible()
    _assert_no_horizontal_overflow(page, "landing_1440")
    page.screenshot(path=str(SCREENSHOT_DIR / "01_landing_1440.png"), full_page=True)

    page.set_viewport_size({"width": 360, "height": 780})
    _assert_no_horizontal_overflow(page, "landing_360")
    page.screenshot(path=str(SCREENSHOT_DIR / "02_landing_360.png"), full_page=True)

    # 2. Explore Sample Batch -> Exceptions & Overview @ 1440 / 768 / 390
    page.set_viewport_size({"width": 1440, "height": 900})
    page.get_by_role("button", name="Explore a sample batch").click()
    page.wait_for_url("**/exceptions", timeout=15000)
    page.wait_for_selector("text=PO-1042", timeout=15000)
    _assert_no_horizontal_overflow(page, "sample_exceptions_1440")

    page.get_by_role("link", name="Overview").click()
    page.wait_for_url("**/overview", timeout=10000)
    page.wait_for_selector("text=12,100.00", timeout=10000)
    _assert_no_horizontal_overflow(page, "sample_overview_1440")
    page.screenshot(path=str(SCREENSHOT_DIR / "03_overview_1440.png"), full_page=True)

    page.set_viewport_size({"width": 768, "height": 1024})
    _assert_no_horizontal_overflow(page, "sample_overview_768")
    page.screenshot(path=str(SCREENSHOT_DIR / "04_overview_768.png"), full_page=True)

    page.set_viewport_size({"width": 390, "height": 844})
    _assert_no_horizontal_overflow(page, "sample_overview_390")
    page.screenshot(path=str(SCREENSHOT_DIR / "05_overview_390.png"), full_page=True)

    # 3. PO-1042 Split Case Detail + PDF Evidence Canvas @ 1440px & 390px
    page.set_viewport_size({"width": 1440, "height": 900})
    page.locator("a", has_text="MFC/25-26/042").first.click()
    page.wait_for_url("**/exceptions/**", timeout=10000)
    page.wait_for_selector("text=BRASS-VALVE-25MM", timeout=10000)
    page.wait_for_selector("canvas[data-pdf-rendered='true']", timeout=15000)
    _assert_no_horizontal_overflow(page, "case_detail_1440")
    page.screenshot(path=str(SCREENSHOT_DIR / "06_case_detail_1440.png"), full_page=True)

    page.set_viewport_size({"width": 390, "height": 844})
    _assert_no_horizontal_overflow(page, "case_detail_390")
    page.screenshot(path=str(SCREENSHOT_DIR / "07_case_detail_390.png"), full_page=False)
    page.get_by_role("tab", name="Evidence (3)").click()
    page.wait_for_selector("canvas[data-pdf-rendered='true']", timeout=15000)
    _assert_no_horizontal_overflow(page, "case_evidence_390")

    # 4. Attach missing 20-unit receipt -> PO-1042 Matched, Reports CSV export, Reset Sample
    page.set_viewport_size({"width": 1366, "height": 860})
    page.fill("#grn-num", "GRN-1042-B")
    page.fill("#grn-qty", "20")
    page.get_by_role("button", name="Attach Receipt & Rerun Match").click()
    page.wait_for_selector("text=Matched", timeout=15000)
    assert "0.00" in page.content()

    page.get_by_role("link", name="Reports").click()
    page.wait_for_url("**/reports", timeout=10000)
    page.wait_for_selector("text=PO-1042", timeout=10000)
    with page.expect_download() as dl_info:
        page.get_by_role("button", name="Download CSV Export").click()
    dl = dl_info.value
    assert dl.suggested_filename.endswith(".csv")

    page.get_by_role("button", name="Reset Sample").click()
    page.wait_for_timeout(800)

    # 5. Private Workspace A: Register, Real Uploads + Corrupt PDF, Edit, Reconcile, Reload
    page.get_by_role("button", name="Create Private Workspace").first.click()
    page.fill("#auth-fullname", "Alice Sharma")
    page.fill("#auth-workspace", "Kiran Distributors E2E")
    page.fill("#auth-email", "alice-e2e@kiran.in")
    page.fill("#auth-password", "StrongPass!2026")
    page.get_by_role("button", name="Create workspace & continue").click()
    page.wait_for_url("**/overview", timeout=15000)
    page.wait_for_selector("text=Kiran Distributors E2E", timeout=10000)

    page.get_by_role("link", name="Reconciliations").click()
    page.wait_for_url("**/reconciliations**", timeout=10000)
    _assert_no_horizontal_overflow(page, "reconciliations_1366")

    page.fill("#batch-title-input", "E2E Real Upload Batch")
    page.get_by_role("button", name="Create Batch").click()
    page.wait_for_selector("text=E2E Real Upload Batch", timeout=10000)

    po_input = page.locator("label:has-text('Choose PO files') input[type='file']")
    po_input.set_input_files(str(FIXTURES_FILES / "02_po_1042.pdf"))
    page.locator("table").get_by_text("02_po_1042.pdf").wait_for(timeout=15000)

    grn_input = page.locator("label:has-text('Choose GRN files') input[type='file']")
    grn_input.set_input_files(str(FIXTURES_FILES / "02_grn_1042_part1.csv"))
    page.locator("table").get_by_text("02_grn_1042_part1.csv").wait_for(timeout=15000)

    inv_input = page.locator("label:has-text('Choose INVOICE files') input[type='file']")
    inv_input.set_input_files(str(FIXTURES_FILES / "02_inv_1042.pdf"))
    page.locator("table").get_by_text("02_inv_1042.pdf").wait_for(timeout=15000)

    inv_input.set_input_files(str(FIXTURES_FILES / "edge_fake_pdf.pdf"))
    page.locator("table").get_by_text("edge_fake_pdf.pdf").wait_for(timeout=15000)
    page.locator("table .badge", has_text="REJECTED").wait_for(timeout=15000)
    page.screenshot(path=str(SCREENSHOT_DIR / "08_reconciliations_1366.png"), full_page=True)

    page.get_by_role("button", name="Run Reconciliation").click()
    page.wait_for_url("**/exceptions**", timeout=15000)
    page.wait_for_selector("text=MFC/25-26/042", timeout=10000)

    page.reload(wait_until="networkidle")
    page.wait_for_selector("text=MFC/25-26/042", timeout=10000)
    case_a_href = page.locator("a", has_text="MFC/25-26/042").first.get_attribute("href")
    assert case_a_href is not None

    # 6. Logout -> Register Workspace B -> Verify strict cross-tenant isolation
    page.get_by_role("button", name="Sign out").click()
    page.wait_for_url("**/", timeout=10000)
    page.get_by_role("button", name="Start reconciliation").first.click()
    page.fill("#auth-fullname", "Bob Verma")
    page.fill("#auth-workspace", "Apex Industries E2E")
    page.fill("#auth-email", "bob-e2e@apex.in")
    page.fill("#auth-password", "StrongPass!2026")
    page.get_by_role("button", name="Create workspace & continue").click()
    page.wait_for_url("**/overview", timeout=15000)
    page.wait_for_selector("text=Apex Industries E2E", timeout=10000)
    assert "MFC/25-26/042" not in page.content()

    page.goto(f"{base_url}{case_a_href}", wait_until="networkidle")
    page.wait_for_timeout(800)
    assert "Mehta Flow Control" not in page.content()


def run_qa() -> None:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="invoiceai_e2e_"))
    db_file = tmp_dir / "e2e.db"
    storage_dir = tmp_dir / "storage"
    db_url = f"sqlite:///{db_file.as_posix()}"

    env = os.environ.copy()
    env["APP_ENV"] = "test"
    env["APP_SECRET_KEY"] = "e2e-test-secret-key-32-bytes-minimum-123"
    env["DATABASE_URL"] = db_url
    env["DIRECT_DATABASE_URL"] = db_url
    env["STORAGE_BACKEND"] = "local"
    env["LOCAL_STORAGE_DIR"] = str(storage_dir)

    alembic_cfg = Config(str(ROOT_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    api_log_fh = (tmp_dir / "api.log").open("w", encoding="utf-8")
    vite_log_fh = (tmp_dir / "vite.log").open("w", encoding="utf-8")

    api_proc = subprocess.Popen(
        [
            str(ROOT_DIR / ".venv" / "Scripts" / "python.exe"),
            "-m",
            "uvicorn",
            "backend.app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        cwd=str(ROOT_DIR),
        env=env,
        stdout=api_log_fh,
        stderr=subprocess.STDOUT,
    )

    vite_proc = subprocess.Popen(
        [
            r"C:\Program Files\nodejs\node.exe",
            str(ROOT_DIR / "frontend" / "node_modules" / "vite" / "bin" / "vite.js"),
            "preview",
            "--host",
            "127.0.0.1",
            "--port",
            "4175",
        ],
        cwd=str(ROOT_DIR / "frontend"),
        env=env,
        stdout=vite_log_fh,
        stderr=subprocess.STDOUT,
    )

    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        _wait_http("http://127.0.0.1:8000/api/health", timeout_s=25)
        _wait_http("http://127.0.0.1:4175/", timeout_s=25)
        base_url = "http://127.0.0.1:4175"

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=CHROME_EXE, headless=True)
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                accept_downloads=True,
            )
            page = context.new_page()
            try:
                _run_browser_checks(page, base_url, console_errors, page_errors)
            except Exception:
                page.screenshot(path=str(SCREENSHOT_DIR / "failure_debug.png"), full_page=True)
                raise
            finally:
                browser.close()

        assert not page_errors, f"Uncaught browser page errors: {page_errors}"
        assert not console_errors, f"Unexpected browser console errors: {console_errors}"
        print("PLAYWRIGHT_E2E_AND_RESPONSIVE_QA_PASSED")
    finally:
        api_proc.terminate()
        vite_proc.terminate()
        try:
            api_proc.wait(timeout=5)
        except Exception:
            api_proc.kill()
        try:
            vite_proc.wait(timeout=5)
        except Exception:
            vite_proc.kill()
        api_log_fh.close()
        vite_log_fh.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    try:
        run_qa()
    except Exception as exc:
        print(f"PLAYWRIGHT_QA_FAILED: {exc}", file=sys.stderr)
        raise

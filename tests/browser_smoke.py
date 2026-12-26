"""Optional interactive dashboard smoke test (requires Playwright + Chromium)."""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from playwright.sync_api import sync_playwright

def main():
    with tempfile.TemporaryDirectory() as folder:
        env=dict(os.environ,CLOUDRESCUE_DATA=folder,CLOUDRESCUE_INTERVAL="0")
        process=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port","8765"],env=env)
        try:
            for _ in range(60):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:8765/api/status",timeout=.5):
                        break
                except Exception:
                    time.sleep(.1)
            else:
                raise RuntimeError("Local test server failed to start.")
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(headless=True)
                page=browser.new_page(viewport={"width":1440,"height":1000})
                errors=[]
                page.on("pageerror",lambda error: errors.append(str(error)))
                page.goto("http://127.0.0.1:8765/")
                page.wait_for_function("document.getElementById('active-region').textContent === 'Primary'")
                page.locator("#record-title").fill("Recovery verification record")
                page.get_by_role("button",name="Save record").click()
                page.get_by_text("Recovery verification record",exact=True).wait_for()
                page.locator("#replicate").click()
                page.wait_for_function("document.querySelector('#region-secondary .region-records').textContent === '4 records'")
                page.locator("#create-backup").click()
                page.wait_for_function("document.getElementById('backup-count').textContent === '2'")
                page.locator("#fail-primary").click()
                page.wait_for_function("document.getElementById('active-region').textContent === 'Secondary'")
                page.get_by_text("Recovery verification record",exact=True).wait_for()
                page.locator("[data-restore]").first.click()
                page.get_by_text("Restore validated",exact=False).wait_for()
                page.locator("#restore-primary").click()
                page.wait_for_function("document.querySelector('#region-primary .region-health').textContent.includes('Healthy')")
                page.locator("#failback").click()
                page.wait_for_function("document.getElementById('active-region').textContent === 'Primary'")
                with page.expect_download() as download:
                    page.get_by_role("link",name="Export PDF").click()
                assert download.value.suggested_filename.endswith(".pdf")
                assert not errors,errors
                mobile=browser.new_page(viewport={"width":390,"height":844})
                mobile.goto("http://127.0.0.1:8765/")
                mobile.wait_for_function("document.getElementById('active-region').textContent === 'Primary'")
                assert mobile.evaluate("document.documentElement.scrollWidth === innerWidth"),"Mobile horizontal overflow"
                browser.close()
                print("Dashboard smoke test passed.")
        finally:
            process.terminate()
            process.wait(timeout=10)

if __name__=="__main__":
    main()

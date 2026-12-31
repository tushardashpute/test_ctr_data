"""Browser check of the React edit flow on the P04A missing-TIN alert; restores the data afterwards. Run from the repo root
with the API up (see tools/e2e_react.py)."""
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, ".")

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 1100})
    pg.goto("http://localhost:8000")
    pg.get_by_label("Username").fill("analyst"); pg.get_by_label("Password").fill("Analyst123!"); pg.keyboard.press("Enter")
    pg.wait_for_selector("tbody tr", timeout=90000)
    pg.get_by_label("Search").fill("P04A"); pg.keyboard.press("Enter"); pg.wait_for_timeout(2500)
    pg.locator("a.link").first.click()
    pg.wait_for_selector("text=validation(s) open", timeout=30000)
    print("before:", pg.locator(".card.error").first.inner_text().replace("\n", " ")[:80])
    pg.get_by_role("button", name="Edit alert").click()
    pg.wait_for_selector("text=missing information", timeout=30000)
    pg.screenshot(path="docs/screenshots/23-react-edit.png")
    try:
        pg.locator("input[id^='persons-'][id$='-tin']").first.fill("TEST-ONLY-P04A")
        pg.get_by_role("button", name="Save corrections").click()
        pg.wait_for_selector("[role=status]", timeout=60000)
        print("after save:", pg.locator("[role=status]").inner_text())
    finally:
        from tests.test_ui_alert_edit import _restore_p04a_tin
        from ctr_ui.alert_edit import load_alert_edit_model, save_alert_corrections
        from ctr_ui.data_access import find_ledger
        ledger = find_ledger()
        alert = next(r for r in __import__("ctr_ui.data_access", fromlist=["x"]).load_operations_view(ledger, refresh_holds=False)["alerts"] if r["Party"] == "P04A")["Alert ID"]
        model = load_alert_edit_model(ledger, alert)
        for person in model["persons"]:
            if person["partyId"] == "P04A":
                person["tin"] = ""
        try:
            save_alert_corrections(ledger, alert, "admin", model)
        except Exception:
            pass
        _restore_p04a_tin()
        print("restored")
    b.close()

"""Browser check of the React slice. Build it (cd ctr_web && npm install && npm run build), start the API
(python -m uvicorn ctr_api.main:app --port 8000), then run this from the repo root."""
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 1000})
    pg.goto("http://localhost:8000")
    pg.get_by_label("Username").fill("admin"); pg.get_by_label("Password").fill("Admin123!"); pg.keyboard.press("Enter")
    pg.wait_for_selector("text=CTRs", timeout=90000); pg.wait_for_selector("tbody tr", timeout=90000)
    print("rows:", pg.locator("tbody tr").count(), "|", pg.locator(".toolbar span").last.inner_text())
    pg.screenshot(path="docs/screenshots/20-react-queue.png")
    pg.get_by_label("Search").fill("P03A"); pg.keyboard.press("Enter"); pg.wait_for_timeout(2500)
    print("search rows:", pg.locator("tbody tr").count())
    pg.locator("a.link").first.click(); pg.wait_for_selector("text=Regulation references", timeout=30000); pg.wait_for_timeout(1000)
    pg.screenshot(path="docs/screenshots/21-react-work-item.png")
    pg.get_by_role("button", name="← Back to queue").click()
    pg.get_by_role("button", name="Ask the regulations").click(); pg.get_by_label("Question").fill("aggregation multiple branches"); pg.keyboard.press("Enter")
    pg.wait_for_selector(".cite", timeout=30000); pg.screenshot(path="docs/screenshots/22-react-regulations.png")
    print("first citation:", pg.locator(".cite").first.inner_text()[:80])
    pg.get_by_role("button", name="Missed CTRs").click(); pg.wait_for_timeout(2500); print("missed page:", pg.locator("main").inner_text()[:90].replace("\n"," "))
    b.close()

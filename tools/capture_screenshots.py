"""Capture UI screenshots with Playwright against a running UI (synthetic data only).

    streamlit run ctr_ui/app.py &            # in another terminal
    python tools/capture_screenshots.py --url http://localhost:8501 --out docs/screenshots

Needs: pip install playwright, and Google Chrome (or run `playwright install chromium` and pass --channel "").
"""
from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import Page, sync_playwright


def settle(page: Page, ms: int = 2500) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(ms)


def login(page: Page, url: str, user: str, password: str) -> None:
    page.goto(url)
    page.get_by_label("Username").fill(user)
    page.get_by_role("textbox", name="Password").fill(password)
    page.keyboard.press("Enter")
    page.wait_for_selector("text=Signed in as", timeout=30000)
    page.wait_for_selector("text=Alerts per page", timeout=90000)
    settle(page, 2500)


def shot(page: Page, out: Path, name: str, full: bool = False) -> None:
    page.screenshot(path=str(out / name), full_page=full)
    print("wrote", name)


def group(page: Page, name: str) -> None:
    page.get_by_text(name, exact=True).first.click()
    settle(page)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8501")
    parser.add_argument("--out", default="docs/screenshots")
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="Admin123!")
    parser.add_argument("--only", default="", help="comma separated screenshot names to take")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel or None, headless=True)
        page = browser.new_page(viewport={"width": 1500, "height": 1400})
        page.goto(args.url)
        settle(page)
        steps = []

        def step(name):
            def deco(fn):
                steps.append((name, fn))
                return fn
            return deco

        wanted = set(filter(None, args.only.split(",")))
        shot(page, out, "01-login.png")
        login(page, args.url, args.user, args.password)
        shot(page, out, "02-alert-queue.png")

        def attempt(name, fn):
            if wanted and name not in wanted:
                return
            try:
                fn()
                shot(page, out, name)
            except Exception as error:  # keep going: one changed screen must not stop the rest
                print("SKIPPED", name, "-", str(error).splitlines()[0][:120])

        def search():
            page.get_by_placeholder("Alert ID, party, date, amount, TIN, transaction").fill("P03A")
            page.get_by_role("button", name="Search").click()
            settle(page, 3000)

        def work_item():
            page.get_by_text("CTR0013707213").first.click()
            settle(page, 4500)

        def references():
            page.get_by_text("Why this CTR?", exact=False).first.click()
            settle(page, 2500)

        def tab_in_group(group_name, tab_name):
            def go():
                page.get_by_text(group_name, exact=True).first.click()
                settle(page, 1500)
                page.get_by_role("tab", name=tab_name).click()
                settle(page, 3000)
            return go

        attempt("09-search-and-paging.png", search)
        attempt("03-work-item.png", work_item)
        attempt("11-regulation-references.png", references)
        for name, grp, tab in (
            ("10-missed-ctrs.png", "Compliance", "Missed CTRs"),
            ("12-ask-the-regulations.png", "Compliance", "Ask the regulations"),
            ("06-reconciliation.png", "Operations", "Reconciliation"),
            ("07-performance.png", "Operations", "Performance"),
            ("08-traceability.png", "Compliance", "Traceability"),
        ):
            attempt(name, tab_in_group(grp, tab))
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

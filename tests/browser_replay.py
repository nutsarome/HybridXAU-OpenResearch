"""Run with a local Replay server. Requires Playwright and Chromium separately."""

from playwright.sync_api import sync_playwright, expect

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda e: print(e.text[:240]) if e.type == "error" else None)
    page.goto("http://127.0.0.1:8765")
    expect(page.locator("#env")).to_contain_text("REPLAY")
    page.wait_for_selector("#resume:enabled")
    page.screenshot(path="runtime/desktop.png")
    for tf in ["H1", "H4", "D1", "M15"]:
        page.locator("#frames button", has_text=tf).click()
        assert page.locator("#frames .active").inner_text() == tf
    page.locator("#pause").click()
    page.wait_for_selector("#pause svg.iconsaga-play-line-still")
    page.locator("#resume").click()
    page.locator("#reason").fill("Isolated replay interaction check")
    page.locator("#ok").click()
    page.wait_for_selector("#veto:enabled")
    expect(page.locator("#manual")).not_to_contain_text("#")
    page.locator("#veto").click()
    page.wait_for_selector("#resume:enabled")
    assert "VETO" in page.locator("#veto").inner_text()
    page.locator("#pause").click()
    page.locator("#filter").select_option("CONTROL")
    page.wait_for_selector("#history td")
    print(page.locator("#history tbody tr").first.inner_text())
    page.locator("#performance").screenshot(path="runtime/perf.png")
    for width in [390, 320, 768, 1280]:
        page.set_viewport_size({"width": width, "height": 840})
        page.evaluate("window.scrollTo(0,0)")
        if width == 390:
            page.screenshot(path="runtime/mobile.png")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), width
    print("Browser JS errors", errors)
    assert not errors
    browser.close()

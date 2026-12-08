from datetime import datetime, timedelta, timezone

from playwright.sync_api import expect, sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database


def test_browser_protocol_registration_precision_versions_and_empty_history(tmp_path):
    with serve_database(tmp_path / "existing.sqlite3") as port, sync_playwright() as driver:
        base = f"http://127.0.0.1:{port}"
        with driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={"width":1280, "height":900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("requestfailed", lambda r: errors.append(r.url))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "422" not in m.text else None)
            page.goto(base + "/goal-forecast")
            page.get_by_role("link", name="Personal forecast evaluation").click()
            expect(page.locator("#protocol-status")).to_have_attribute("data-status", "NO_PROTOCOL")
            page.get_by_role("link", name="Create the reference as-known snapshot").click()
            page.get_by_role("button", name="Save snapshot").click()
            expect(page.get_by_role("heading",name="Snapshot evidence")).to_be_visible()
            page.get_by_role("link", name="Personal forecast evaluation").click()
            precise = "12.345678901234567890123456789012"
            fields = {"Protocol name":"First", "Benchmark distance (m)":"42195", "Minimum time before start (s)":"600",
                      "Maximum time before start (s)":"86400", "Calibration workouts":"2", "Subsequent verification workouts":"2",
                      "Nominal coverage (fraction)":"0.95", "Required observed coverage (fraction)":"0.75", "Maximum mean absolute error (s)":precise}
            for label,value in fields.items():
                page.get_by_label(label,exact=True).fill(value)
            page.get_by_label("Benchmark category").select_option("RACE")
            page.get_by_label("Forecast method").select_option("LAST_COMPARABLE")
            page.get_by_role("button",name="Register protocol",exact=True).click()
            expect(page.get_by_role("status")).to_contain_text("cannot resolve")
            page.get_by_label("Nominal coverage (fraction)").fill("0.6")
            submit = page.get_by_role("button",name="Register protocol",exact=True)
            submit.focus()
            page.keyboard.press("Enter")
            expect(page.get_by_role("heading",name="First",exact=True)).to_be_visible()
            first = page.locator("#protocol-record").get_attribute("data-id")
            expect(page.get_by_label("Maximum mean absolute error (s)")).to_have_value(precise)
            page.get_by_label("Benchmark name",exact=True).fill("Spring trial")
            page.get_by_label("Scheduled start (ISO time with UTC offset)").fill((datetime.now(timezone.utc)+timedelta(hours=4)).isoformat())
            page.get_by_role("button",name="Freeze benchmark forecast").click()
            expect(page.get_by_role("link",name="Spring trial")).to_be_visible()
            expect(page.get_by_text("NO_COMPARABLE_BASELINE",exact=False)).to_be_visible()
            assert page.request.get(base + page.get_by_role("link",name="Spring trial").get_attribute("href")).json()["kind"] == "PROSPECTIVE"
            page.get_by_label("Protocol name").fill("Second")
            page.get_by_role("button",name="Register replacement protocol").click()
            expect(page.get_by_role("heading",name="Second",exact=True)).to_be_visible()
            second = page.locator("#protocol-record").get_attribute("data-id")
            assert first != second
            for identity,name in [(first,"First"),(second,"Second")]:
                stored = page.request.get(base + "/api/personal-forecast",params={"protocol_id":identity}).json()
                assert stored["protocol"]["config"]["name"] == name
                assert stored["protocol"]["config"]["max_mae_s"] == precise
            page.set_viewport_size({"width":390, "height":844})
            page.get_by_role("link",name="First ·",exact=False).click()
            expect(page.locator("#protocol-status")).to_have_attribute("data-status","SUPERSEDED")
            assert not page.get_by_role("button",name="Register replacement protocol").count()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors

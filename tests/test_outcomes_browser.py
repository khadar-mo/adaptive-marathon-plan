"""Actual browser closeout, exact saved values, keyboard, errors and history."""
import asyncio

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database
from test_outcomes import setup, WEEK, API


@pytest.mark.parametrize("high_id", [None, 9007199254740992])
def test_outcome_browser_saved_snapshot_note_precision_history_and_keyboard(tmp_path, high_id):
    path = tmp_path / "outcomes.sqlite3"
    if high_id:
        from storage import Store
        with Store(path).connect(write=True, create=True) as db:
            db.execute("INSERT INTO activities(id,name,sport,metric_sources) VALUES(?,?,?,?)", (high_id, "Synthetic nonrunning legacy row", "cycling", "{}"))
    with serve_database(path) as port:
        host = f"http://127.0.0.1:{port}"
        async def seed():
            async with httpx.AsyncClient(base_url=host, timeout=60, trust_env=False) as client:
                plan, snapshot, raw = await setup(client)
                response = await client.post(API, json=raw)
                assert response.status_code == 200, response.text
                return response.json(), snapshot
        saved, snapshot = asyncio.run(seed())
        original = saved["record"]
        with sync_playwright() as driver, driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors, failed, console = [], [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("requestfailed", lambda req: errors.append(req.url))
            page.on("console", lambda message: console.append(message.text) if message.type == "error" else None)
            page.on("response", lambda response: failed.append(response.status) if response.status >= 400 else None)
            page.goto(host + "/planner?week=" + WEEK)
            page.get_by_role("link", name="Audit and outcomes", exact=True).press("Enter")
            expect(page.locator("#closeout-record")).to_have_attribute("data-version", original["version_id"])
            expect(page.get_by_label("Outcome snapshot", exact=True)).to_have_value(snapshot["id"])
            expect(page.get_by_label("Outcome for short", exact=True)).to_have_value("SHORTENED")
            expect(page.get_by_label("Actual run for short", exact=True)).to_have_value(str(original["sessions"][0]["actual_activity_id"]))
            form = page.locator("#closeout-editor")
            form.get_by_label("Notes for unknown", exact=True).fill("Reported later; no altered metre measurements")
            form.get_by_label("Recorded by", exact=True).fill("Synthetic runner")
            form.get_by_label("Recording reason", exact=True).fill("Edit an unrelated note")
            form.get_by_role("checkbox").check()
            with page.expect_response(host + API) as response:
                form.get_by_role("button", name="Save closeout", exact=True).press("Enter")
            assert response.value.status == 200, response.value.text()
            edited = page.request.get(host + API).json()["current"]
            expect(page.locator("#closeout-record")).to_have_attribute("data-version", edited["version_id"])
            assert edited["submitted"]["note"] == original["submitted"]["note"]
            assert edited["sessions"][0]["actual"]["source_distance_m"] == "7999.5"
            assert edited["sessions"][0]["actual"] == original["sessions"][0]["actual"]
            assert edited["sessions"][0]["actual_activity_id"] == original["sessions"][0]["actual_activity_id"]
            assert page.request.get(host + API + "/versions/" + original["version_id"]).json() == original
            # Errors remain visible; a missing actual does not turn into completion.
            form = page.locator("#closeout-editor")
            form.get_by_label("Outcome for unknown", exact=True).select_option("COMPLETED")
            form.get_by_label("Recorded by", exact=True).fill("Synthetic runner")
            form.get_by_label("Recording reason", exact=True).fill("Rejected empty completion link")
            form.get_by_role("checkbox").check()
            with page.expect_response(host + API) as response:
                form.get_by_role("button", name="Save closeout", exact=True).press("Enter")
            assert response.value.status == 422
            expect(form.get_by_role("status")).to_contain_text("require an actual link")
            assert page.request.get(host + API).json()["current"] == edited
            for width in (1280, 375):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path=str(tmp_path / f"outcomes-{width}.png"), full_page=True)
            page.goto(host + "/audit?week=" + WEEK + "&version=" + saved["planner_revision"]["version_id"])
            expect(page.locator("#closeout-record")).to_have_attribute("data-version", original["version_id"])
            assert page.locator("#closeout-editor").count() == 0
            assert page.request.get(host + API + "/versions/" + original["version_id"] + "/replay").json()["status"] == "IDENTICAL"
            assert not errors and failed == [422]
            assert all("Failed to load resource" in message and "422" in message for message in console)

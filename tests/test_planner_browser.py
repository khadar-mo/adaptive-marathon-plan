"""Real browser decisions, source inspection and lossless note-only session edits."""
from datetime import datetime
import json
import time

from playwright.sync_api import expect, sync_playwright
from demo_recordings import convert_datetime_to_timestamp
from test_fitness import steady
from test_fit_browser import chrome_executable
from test_health import serve_database
from test_planner import T, WEEK, BASE
from test_workload import coverage


def test_planner_explicit_decisions_precise_edits_mobile_and_keyboard(tmp_path):
    with serve_database(tmp_path / "runs.sqlite3") as port, sync_playwright() as driver:
        base = f"http://127.0.0.1:{port}"
        with driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={"width":1280, "height":900})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda message: errors.append(message.text) if message.type in ("error", "warning") else None)
            page.on("requestfailed", lambda request: errors.append(request.url))
            for i, distance in enumerate((14000.5,13999.5)):
                start = convert_datetime_to_timestamp(datetime.fromisoformat(f"2026-10-{26+i}T10:00:00+00:00"))
                response = page.request.post(base + "/api/imports/fit", multipart={"files":{"name":f"fixture-{i}.fit","mimeType":"application/octet-stream","buffer":steady(i,distance=distance,elapsed=3600,start=start)}})
                assert response.status == 202
                deadline = time.monotonic() + 15
                while (report := page.request.get(base + response.headers["location"]).json())["state"] == "running":
                    assert time.monotonic() < deadline, "Synthetic FIT import did not finish"
                    page.wait_for_timeout(50)
                assert report["state"] == "complete", report
            census = coverage(source_id="browser-start",basis="START",lower_utc="2026-10-26T00:00:00Z",upper_utc=T,upper_inclusive=True,observed_through=T,reported_at=T)
            assert page.request.post(base + "/api/workload/import", multipart={"file":{"name":"census.json","mimeType":"application/json","buffer":json.dumps(census).encode()}}).status == 200
            snapshot = page.request.post(base + "/api/snapshots",data={"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"}).json()
            page.goto(base + "/history")
            page.get_by_role("link",name="Planner",exact=True).press("Enter")
            page.get_by_label("Week beginning Monday",exact=True).fill(WEEK)
            page.get_by_role("button",name="Open week",exact=True).press("Enter")
            expect(page).to_have_url(base + "/planner?week=" + WEEK)

            def form(button):
                return page.locator("form").filter(has=page.get_by_role("button",name=button,exact=True))

            def submit(label, expected_revision):
                field = form(label)
                field.get_by_label("Decided by",exact=True).fill("Synthetic browser runner")
                field.get_by_label("Reason",exact=True).fill("Explicit browser decision")
                with page.expect_response(base + BASE + "/events") as response:
                    field.get_by_role("button",name=label,exact=True).press("Enter")
                assert response.value.status == 200
                current = page.request.get(base + BASE).json()["current"]
                assert current["revision"] == expected_revision
                # Same-URL save must display this specific committed revision.
                expect(page.locator("#planner-record")).to_have_attribute("data-version",current["version_id"])
                return current

            choice = form("Prepare target proposal")
            choice.get_by_label("Saved FitnessSnapshot",exact=True).select_option(snapshot["id"])
            choice.get_by_label("Weekly target (whole metres)",exact=True).fill("80000")
            initial = submit("Prepare target proposal",1)
            assert initial["active_approved_m"] is None
            expect(page.get_by_text("28,001 m",exact=True).first).to_be_visible()
            page.reload()
            assert page.request.get(base + BASE).json()["current"] == initial  # Viewing never approves.
            form("Approve weekly target").get_by_label("I approve the selected weekly distance target",exact=True).check()
            approved = submit("Approve weekly target",2)
            assert approved["remaining_m"] == 51999 and approved["status"] == "CONFLICT"
            expect(page.get_by_text("51,999 m",exact=True)).to_be_visible()
            assert page.request.get(base + page.get_by_role("link",name="Frozen source and ownership",exact=True).first.get_attribute("href")).status == 200
            session = {"session_id":"precise", "category":"EASY", "purpose":"Retain exact source times", "distance_m":2000,
                       "start":{"local":"2026-10-28T23:45:00.123456"}, "end":{"local":"2026-10-29T00:15:00.123456"}, "upper_duration_s":1800}
            minute = {**session,"session_id":"minute", "start":{"local":"2026-10-29T08:00"}, "end":{"local":"2026-10-29T09:00"}}
            response = page.request.post(base + BASE + "/events",data={"action":"EDIT_SESSIONS","request_id":"api-precise","expected_revision":approved["version_id"],
                "actor":"Synthetic runner","reason":"API seed with supported precision", "snapshot_id":snapshot["id"],"sessions":[session,minute]})
            assert response.status == 200, response.text()
            seeded = response.json()["record"]
            page.goto(base + "/planner?week=" + WEEK)
            page.get_by_text("Edit candidate session records",exact=True).click()
            editor = form("Save candidate sessions")
            assert json.loads(editor.get_by_label("Candidate sessions (JSON)",exact=True).input_value())[0]["start"]["local"] == session["start"]["local"]
            edited = submit("Save candidate sessions",4)
            assert edited["sessions"] == seeded["sessions"]
            assert edited["sessions"][0]["start"]["utc"] == "2026-10-28T23:45:00.123456+00:00"
            assert edited["sessions"][1]["submitted"]["start"]["local"] == "2026-10-29T08:00"
            assert page.request.get(base + BASE + "/versions/" + seeded["version_id"]).json() == seeded
            page.screenshot(path=str(tmp_path / "planner-desktop.png"), full_page=True)
            page.set_viewport_size({"width":375,"height":850})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(tmp_path / "planner-mobile.png"), full_page=True)
            page.get_by_role("link",name="Planner contract",exact=True).press("Enter")
            expect(page.get_by_role("heading",level=1)).to_have_text("Planner contract")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors

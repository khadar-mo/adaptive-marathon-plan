"""Runner workflow on real HTTP/Chromium, including exact unrelated-field edits."""
from datetime import date, datetime, timedelta, timezone
import json
import time

from playwright.sync_api import expect, sync_playwright

from demo_recordings import convert_datetime_to_timestamp
from test_baseline import BASE, PLAN, RECENT, OLDER, T, WEEK, census, submission
from test_fitness import steady
from test_fit_browser import chrome_executable
from test_health import serve_database


def capture(page, base):
    response = page.request.post(base+"/api/snapshots",data={"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})
    assert response.status == 200, response.text()
    return response.json()


def test_baseline_review_precise_edit_approval_rejection_stale_and_mobile(tmp_path):
    exact = "0.020000000000000000000000000001"
    with serve_database(tmp_path/"runs.sqlite3") as port, sync_playwright() as driver:
        base = f"http://127.0.0.1:{port}"
        with driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={"width":1280,"height":900})
            errors, console_errors, bad_responses = [], [], []
            page.on("pageerror",lambda error:errors.append(str(error)))
            page.on("requestfailed",lambda request:errors.append(request.url))
            page.on("console",lambda msg:console_errors.append(msg.text) if msg.type in ("warning","error") else None)
            page.on("response",lambda response:bad_responses.append(response.status) if response.status>=400 else None)
            for index,(week,distance) in enumerate(OLDER+RECENT):
                start = datetime.combine(date.fromisoformat(week)+timedelta(days=1),datetime.min.time(),timezone.utc)
                raw = steady(index,distance=distance,elapsed=300,start=convert_datetime_to_timestamp(start))
                response = page.request.post(base+"/api/imports/fit",multipart={"files":{"name":week+".fit","mimeType":"application/octet-stream","buffer":raw}})
                assert response.status == 202, response.text()
                deadline = time.monotonic()+15
                while (report:=page.request.get(base+response.headers["location"]).json())["state"] == "running":
                    assert time.monotonic()<deadline, "Synthetic FIT import did not finish"
                    page.wait_for_timeout(50)
                assert report["state"] == "complete", report
            response = page.request.post(base+"/api/workload/import",multipart={"file":{"name":"census.json","mimeType":"application/json",
                "buffer":json.dumps([census(week) for week,_ in OLDER+RECENT]).encode()}})
            assert response.status == 200, response.text()
            snapshot = capture(page,base)
            page.goto(base+"/history")
            page.get_by_role("link",name="Planner",exact=True).press("Enter")
            page.get_by_label("Week beginning Monday",exact=True).fill(WEEK)
            page.get_by_role("button",name="Open week",exact=True).press("Enter")
            expect(page).to_have_url(base+"/planner?week="+WEEK)
            page.get_by_role("link",name="Starting weekly distance",exact=True).press("Enter")
            expect(page.get_by_role("heading",level=1)).to_have_text("Starting weekly distance")

            def form(label):
                return page.locator("form").filter(has=page.get_by_role("button",name=label,exact=True))

            def submit(label, *, status=200):
                box = form(label)
                box.get_by_label("Decided by",exact=True).fill("Synthetic browser runner")
                box.get_by_label("Decision reason",exact=True).fill("Explicit synthetic baseline decision")
                route = BASE+"/proposals" if label=="Prepare baseline review" else PLAN+"/events"
                with page.expect_response(base+route) as response:
                    box.get_by_role("button",name=label,exact=True).press("Enter")
                assert response.value.status == status
                if status != 200:
                    expect(box.get_by_role("status")).not_to_have_text("Saving…")
                    return None
                record = page.request.get(base+(BASE if label=="Prepare baseline review" else PLAN)).json()["current"]
                # Every same-URL save waits for the newly committed immutable revision.
                target = "#baseline-record" if label=="Prepare baseline review" else "#baseline-plan"
                expect(page.locator(target)).to_have_attribute("data-version",record["version_id"])
                return record

            initial = submit("Prepare baseline review")
            assert initial["analysis"]["proposed_m"] == 48500
            state = page.request.get(base+BASE).json()
            page.reload()
            assert page.request.get(base+BASE).json() == state
            assert state["plan"]["active_approved_m"] is None
            expect(page.get_by_text("71,000 m median across weeks 2026-06-01, 2026-06-08, 2026-06-15.",exact=True)).to_be_visible()
            source = page.get_by_role("link",name="Run 4, week 2026-10-26",exact=True).get_attribute("href")
            assert page.request.get(base+source).status == 200

            raw = submission(snapshot,request_id="precise-api-seed",expected_baseline=initial["version_id"],expected_revision=initial["planner_revision_id"],
                             alpha=exact,manual_target_m=47001,manual_target_reason="Precise runner-entered alternative",note="Original note")
            response = page.request.post(base+BASE+"/proposals",data=raw)
            assert response.status == 200, response.text()
            precise = response.json()["record"]
            page.reload()
            editor = form("Prepare baseline review")
            expect(editor.get_by_label("History reclaim alpha",exact=True)).to_have_value(exact)
            editor.get_by_label("Review note",exact=True).fill("Only this note changed")
            revised = submit("Prepare baseline review")
            assert revised["configuration"] == precise["configuration"]
            assert revised["analysis"] == precise["analysis"]
            assert revised["submitted"]["manual_target_m"] == 47001
            assert page.request.get(base+BASE+"/versions/"+precise["version_id"]).json() == precise
            assert page.request.get(base+BASE+"/versions/"+precise["version_id"]+"/replay").json()["status"] == "IDENTICAL"

            form("Reject this baseline").get_by_label("I reject this candidate; keep any approved target",exact=True).check()
            rejected = submit("Reject this baseline")
            assert rejected["active_approved_m"] is None
            expect(page.locator("#baseline-decision")).to_contain_text("REJECTED")
            choice = submit("Prepare baseline review")
            approve = form("Approve selected baseline")
            approve.get_by_label("Baseline option",exact=True).select_option("manual")
            approve.get_by_label("I explicitly approve this selected target and its stated use of history",exact=True).check()
            approved = submit("Approve selected baseline")
            assert approved["active_approved_m"] == approved["original_approved_m"] == 47001
            assert approved["activation_status"] == "BLOCKED"
            page.reload()
            assert page.request.get(base+PLAN).json()["current"] == approved

            # A visible validation failure and stale browser edit preserve both current ledgers.
            editor = form("Prepare baseline review")
            editor.get_by_label("History reclaim alpha",exact=True).fill("NaN")
            submit("Prepare baseline review",status=422)
            assert page.request.get(base+BASE).json()["current"] == choice
            editor.get_by_label("History reclaim alpha",exact=True).fill(exact)
            raw.update(request_id="concurrent-edit",expected_baseline=choice["version_id"],expected_revision=approved["version_id"])
            response = page.request.post(base+BASE+"/proposals",data=raw)
            assert response.status == 200, response.text()
            concurrent = response.json()["record"]
            submit("Prepare baseline review",status=409)
            assert page.request.get(base+BASE).json()["current"] == concurrent
            page.reload()
            # Ordinary zero alpha is also kept exactly when selected again.
            form("Prepare baseline review").get_by_label("History reclaim alpha",exact=True).fill("0.00")
            normal = submit("Prepare baseline review")
            assert normal["configuration"]["alpha"] == "0.00" and normal["analysis"]["proposed_m"] == 48500
            assert page.request.get(base+PLAN).json()["current"]["active_approved_m"] == 47001
            for width in (1280,375):
                page.set_viewport_size({"width":width,"height":850})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path=str(tmp_path/f"baseline-{width}.png"),full_page=True)
            assert not errors
            assert bad_responses == [422,409]
            assert all("Failed to load resource" in value and any(str(status) in value for status in (422,409)) for value in console_errors)


def test_insufficient_browser_manual_target_stays_explicit(tmp_path):
    with serve_database(tmp_path/"runs.sqlite3") as port, sync_playwright() as driver:
        base = f"http://127.0.0.1:{port}"
        with driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={"width":390,"height":844})
            capture(page,base)
            page.goto(base+"/baseline?week="+WEEK)
            editor=page.locator("form").filter(has=page.get_by_role("button",name="Prepare baseline review",exact=True))
            editor.get_by_label("Decided by",exact=True).fill("Synthetic runner")
            editor.get_by_label("Decision reason",exact=True).fill("Review missing history")
            with page.expect_response(base+BASE+"/proposals") as response:
                editor.get_by_role("button",name="Prepare baseline review",exact=True).press("Enter")
            assert response.value.status == 200
            record=page.request.get(base+BASE).json()["current"]
            expect(page.locator("#baseline-record")).to_have_attribute("data-version",record["version_id"])
            expect(page.get_by_text("No inferred target can be approved.",exact=True)).to_be_visible()
            assert page.get_by_role("button",name="Approve selected baseline",exact=True).count()==0
            editor.get_by_label("Alternative starting target (whole metres, optional)",exact=True).fill("32123")
            editor.get_by_label("Reason for the entered target",exact=True).fill("Explicit starting target while locating files")
            editor.get_by_label("Decided by",exact=True).fill("Synthetic runner")
            editor.get_by_label("Decision reason",exact=True).fill("Prepare runner-supplied option")
            with page.expect_response(base+BASE+"/proposals") as response:
                editor.get_by_role("button",name="Prepare baseline review",exact=True).press("Enter")
            assert response.value.status == 200
            record=page.request.get(base+BASE).json()["current"]
            expect(page.locator("#baseline-record")).to_have_attribute("data-version",record["version_id"])
            assert record["analysis"]["status"]=="BASELINE_INSUFFICIENT"
            box=page.locator("form").filter(has=page.get_by_role("button",name="Approve selected baseline",exact=True))
            box.get_by_label("Decided by",exact=True).fill("Synthetic runner")
            box.get_by_label("Decision reason",exact=True).fill("I explicitly confirm 32123 metres with missing history")
            box.get_by_label("I explicitly approve this selected target and its stated use of history",exact=True).check()
            with page.expect_response(base+PLAN+"/events") as response:
                box.get_by_role("button",name="Approve selected baseline",exact=True).press("Enter")
            assert response.value.status == 200
            approved=page.request.get(base+PLAN).json()["current"]
            expect(page.locator("#baseline-plan")).to_have_attribute("data-version",approved["version_id"])
            assert approved["active_approved_m"]==32123 and approved["activation_status"]=="BLOCKED"
            expect(page.get_by_text("BASELINE_INSUFFICIENT",exact=True).first).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

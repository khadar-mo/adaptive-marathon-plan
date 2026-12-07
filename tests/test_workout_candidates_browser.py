"""Real Chromium editing, alternate selection, stale saves and precise round trips."""
import asyncio

import httpx
from playwright.sync_api import expect, sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database
from test_workout_candidates import BASE, PLAN, WEEK, policy, seed, submission


def test_candidate_review_keyboard_exact_edit_and_failures(tmp_path):
    exact = "0.250000000000000000000000000001"
    with serve_database(tmp_path / "runs.sqlite3") as port:
        base = f"http://127.0.0.1:{port}"
        async def source():
            async with httpx.AsyncClient(base_url=base,timeout=30,trust_env=False) as client:
                return await seed(client)
        plan, choices, _, _ = asyncio.run(source())
        with sync_playwright() as driver, driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page=browser.new_page(viewport={"width":1280,"height":900})
            errors=[]; failed=[]; console=[]
            page.on("pageerror",lambda error:errors.append(str(error)))
            page.on("requestfailed",lambda request:errors.append(request.url))
            page.on("response",lambda response:failed.append(response.status) if response.status>=400 else None)
            page.on("console",lambda msg:console.append(msg.text) if msg.type=="error" else None)
            page.goto(base+"/planner?week="+WEEK)
            page.get_by_role("link",name="Workout candidates",exact=True).press("Enter")
            form=page.locator("#candidate-editor")
            form.get_by_label("Preparation phase",exact=True).select_option("BUILD")
            form.get_by_label("Primary adaptation objective",exact=True).fill("Synthetic endurance arithmetic")
            form.get_by_label("Use explicitly configured scoring",exact=True).check()
            entries={"Minimum long run (metres)":"28000","Maximum long run (metres)":"28200","Reference weekly share":"0.30",
                "Time-on-feet reference (seconds)":"10000","Comparable long-run lookback (days)":"60",
                "Fraction weight":"1","History weight":"2","Time weight":exact,"Spike weight":"3",
                "Fraction normalization":"0.1","History normalization":"1","Time normalization":"2","Spike normalization":"0.2"}
            for label,value in entries.items(): form.get_by_label(label,exact=True).fill(value)
            form.get_by_label("Time pressure power",exact=True).select_option("2")
            for choice in choices:
                box=form.locator('[data-template]').filter(has=page.get_by_label("Proposed dates for "+choice["template_id"]+" revision 1",exact=True))
                box.get_by_role("checkbox").check()
                box.get_by_label("Proposed dates for "+choice["template_id"]+" revision 1",exact=True).fill(", ".join(choice["dates"]))

            def save(expected=200):
                editor=page.locator("#candidate-editor")
                editor.get_by_label("Decided by",exact=True).fill("Synthetic runner")
                editor.get_by_label("Decision reason",exact=True).fill("Explicit candidate review")
                with page.expect_response(base+BASE+"/proposals") as response:
                    editor.get_by_role("button",name="Prepare workout review",exact=True).press("Enter")
                assert response.value.status==expected,response.value.text()
                if expected!=200:
                    expect(editor.get_by_role("status")).not_to_have_text("Saving…")
                    return None
                record=page.request.get(base+BASE).json()["current"]
                expect(page.locator("#workout-candidate-record")).to_have_attribute("data-version",record["version_id"])
                return record

            first=save()
            assert first["result"]["selected_total_m"]==80000
            expect(page.get_by_text("Work blocks: 6,000 m; other running: 21,000 m.",exact=False)).to_be_visible()
            assert page.request.get(base+PLAN).json()["current"]==plan
            expect(form.get_by_label("Time weight",exact=True)).to_have_value(exact)
            # The browser starts with server-rendered exact strings, so there is
            # no asynchronous initializer that can overwrite newly typed input.
            form.get_by_label("Review note",exact=True).fill("Only this note changed")
            note=save()
            assert note["configuration"]==first["configuration"] and note["result"]==first["result"]
            assert page.request.get(base+BASE+"/versions/"+first["version_id"]).json()==first
            assert page.request.get(base+BASE+"/versions/"+first["version_id"]+"/replay").json()["status"]=="IDENTICAL"
            alternative=note["result"]["long_run_alternative"]
            form.get_by_label("Long Run choice",exact=True).select_option(alternative["option_id"])
            selected=save()
            assert [r["distance_m"] for r in selected["result"]["selected"]]==[28100,27000,24900]
            easy=selected["result"]["alternatives"]["EASY"][0]
            assert easy["distance_m"]==24900
            form.get_by_label("Easy choice",exact=True).select_option(easy["option_id"])
            selected=save()
            assert next(o for o in selected["result"]["selected"] if o["role"]=="EASY")["option_id"]==easy["option_id"]
            form.get_by_label("Minimum long run (metres)",exact=True).fill("28001")
            save(422)
            assert page.request.get(base+BASE).json()["current"]==selected
            form.get_by_label("Minimum long run (metres)",exact=True).fill("28000")
            raw={**selected["submitted"],"request_id":"concurrent-browser-edit","expected_candidates":selected["version_id"],"note":"Other editor saved"}
            response=page.request.post(base+BASE+"/proposals",data=raw)
            assert response.status==200,response.text()
            concurrent=response.json()["record"]
            save(409)
            assert page.request.get(base+BASE).json()["current"]==concurrent
            page.reload()
            for width in (1280,375):
                page.set_viewport_size({"width":width,"height":900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path=str(tmp_path/f"workout-candidates-{width}.png"),full_page=True)
            source=page.get_by_role("link",name="Run 2",exact=True).get_attribute("href")
            assert page.request.get(base+source).status==200
            source_template=page.get_by_role("link",name="Inspect this template",exact=True).first.get_attribute("href")
            assert "?version_id=" in source_template
            template_page=page.request.get(base+source_template)
            assert template_page.status==200 and 'id="template-editor"' not in template_page.text()
            page.goto(base+"/workout-candidates?week="+WEEK+"&version="+first["version_id"])
            assert page.locator("#candidate-editor").count()==0
            expect(page.locator("#workout-candidate-record")).to_have_attribute("data-version",first["version_id"])
            assert not errors
            assert failed==[422,409]
            assert all("Failed to load resource" in value and any(str(status) in value for status in (422,409)) for value in console)


def test_unrelated_browser_edits_preserve_multiline_provenance_exactly(tmp_path):
    objective = "\nSynthetic endurance\r\nobjective <frozen>\n"
    name = "\nSynthetic\r\ncalibration"
    source_ref = "\r\nfixture:source-A\r\nfixture:source-B\n"
    original_note = "\r\nOriginal note\n"
    with serve_database(tmp_path / "multiline.sqlite3") as port:
        base = f"http://127.0.0.1:{port}"

        async def source():
            async with httpx.AsyncClient(base_url=base, timeout=30, trust_env=False) as client:
                plan, choices, _, _ = await seed(client)
                response = await client.post(BASE + "/proposals", json=submission(
                    plan, choices, adaptation_objective=objective, note=original_note,
                    intensity_model={"name": name, "source_ref": source_ref,
                        "evidence_known_at": "2026-11-20T00:00:00Z",
                        "mappings": [{"method": "fixture", "calibration": "fixture", "band": "easy", "research_band": "low"}]}))
                assert response.status_code == 200, response.text
                return plan, response.json()["record"]

        plan, first = asyncio.run(source())
        with sync_playwright() as driver, driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page()
            page.goto(base + "/workout-candidates?week=" + WEEK)

            def save():
                form = page.locator("#candidate-editor")
                form.get_by_label("Decided by", exact=True).fill("Synthetic runner")
                form.get_by_label("Decision reason", exact=True).fill("Review saved inputs")
                with page.expect_response(base + BASE + "/proposals") as response:
                    form.get_by_role("button", name="Prepare workout review", exact=True).press("Enter")
                assert response.value.status == 200, response.value.text()
                record = page.request.get(base + BASE).json()["current"]
                expect(page.locator("#workout-candidate-record")).to_have_attribute("data-version", record["version_id"])
                return record

            # A new decision must retain even legal leading newlines and CRLF
            # that HTML textarea parsing normalizes for display.
            same = save()
            assert same["submitted"]["adaptation_objective"] == objective
            assert same["submitted"]["intensity_model"]["name"] == name
            assert same["submitted"]["intensity_model"]["source_ref"] == source_ref
            assert same["submitted"]["note"] == original_note
            assert same["configuration"] == first["configuration"] and same["result"] == first["result"]
            page.get_by_label("Review note", exact=True).fill("Only this note\nchanged")
            edited = save()
            assert edited["submitted"]["note"] == "Only this note\nchanged"
            assert edited["configuration"] == first["configuration"] and edited["result"] == first["result"]
            assert page.request.get(base + BASE + "/versions/" + first["version_id"]).json() == first
            assert page.request.get(base + BASE + "/versions/" + first["version_id"] + "/replay").json()["status"] == "IDENTICAL"
            assert page.request.get(base + PLAN).json()["current"] == plan

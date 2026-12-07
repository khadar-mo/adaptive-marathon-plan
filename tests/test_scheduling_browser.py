"""Actual Chromium: exact policy edits, consent, errors and immutable history."""
import asyncio
import httpx
from playwright.sync_api import expect, sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database
from test_scheduling import future_setup, request, config


def test_scheduling_exact_edits_keyboard_warnings_and_history(tmp_path):
    exact="0.000000000000000000000000000001"
    note="\nOriginal scheduling\r\nnotes <exact>\n"
    with serve_database(tmp_path/"scheduling.sqlite3") as port:
        base=f"http://127.0.0.1:{port}"
        async def seed():
            async with httpx.AsyncClient(base_url=base,timeout=60,trust_env=False) as client:
                week,plan,candidate=await future_setup(client)
                cfg=config();cfg["weights"]["spike"]=exact
                response=await client.post("/api/scheduling/weeks/"+week+"/reallocate",json=request(plan,candidate,config=cfg,note=note))
                assert response.status_code==200,response.text
                return week,response.json()["record"]
        week,original=asyncio.run(seed())
        api=base+"/api/scheduling/weeks/"+week
        with sync_playwright() as driver,driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page=browser.new_page(viewport={"width":1280,"height":900})
            errors=[];console=[];failed=[]
            page.on("pageerror",lambda error:errors.append(str(error)))
            page.on("requestfailed",lambda req:errors.append(req.url))
            page.on("console",lambda msg:console.append(msg.text) if msg.type=="error" else None)
            page.on("response",lambda response:failed.append(response.status) if response.status>=400 else None)
            page.goto(base+"/planner?week="+week)
            page.get_by_role("link",name="Exact-distance scheduling",exact=True).press("Enter")
            expect(page.locator("#schedule-record")).to_have_attribute("data-version",original["version_id"])
            expect(page.get_by_label("Session exposure weight",exact=True)).to_have_value(exact)

            def save(expected=200):
                form=page.locator("#schedule-editor")
                form.get_by_label("Decided by",exact=True).fill("Synthetic runner")
                form.get_by_label("Decision reason",exact=True).fill("Review saved allocation")
                with page.expect_response(api+"/reallocate") as response:
                    form.get_by_role("button",name="Reallocate exact target",exact=True).press("Enter")
                assert response.value.status==expected,response.value.text()
                if expected!=200:
                    expect(form.get_by_role("status")).not_to_have_text("Saving…")
                    return None
                saved=page.request.get(api).json()["current"]
                expect(page.locator("#schedule-record")).to_have_attribute("data-version",saved["version_id"])
                return saved

            # Server-initialized strings preserve precision and HTML-normalized
            # CRLF/leading newlines when another field is edited.
            page.get_by_label("Search budget",exact=True).fill("2100")
            saved=save()
            assert saved["submitted"]["note"]==note
            assert saved["submitted"]["config"]["weights"]["spike"]==exact
            page.get_by_label("Scheduling note",exact=True).fill("Only this note changed")
            edited=save()
            assert edited["submitted"]["config"]==saved["submitted"]["config"]
            assert page.request.get(api+"/versions/"+original["version_id"]).json()==original
            assert page.request.get(api+"/versions/"+original["version_id"]+"/replay").json()["status"]=="IDENTICAL"
            page.get_by_label("Session exposure weight",exact=True).fill("-1")
            save(422)
            assert page.request.get(api).json()["current"]==edited
            page.get_by_label("Session exposure weight",exact=True).fill(exact)
            state=page.request.get(api).json()
            raw={**edited["submitted"],"request_id":"other-editor","expected_revision":edited["planner_revision_id"],
                "expected_schedule":edited["version_id"],"candidates_version":state["candidates"]["version_id"],"note":"Concurrent edit"}
            response=page.request.post(api+"/reallocate",data=raw)
            assert response.status==200,response.text()
            save(409)
            page.reload()
            # Explicit consent is a separate keyboard-driven action bound to all
            # warnings of this exact candidate, never a target approval.
            form=page.locator("#schedule-approval")
            expect(form).to_be_visible()
            for checkbox in form.get_by_role("checkbox").all():checkbox.check()
            form.get_by_label("Approval by",exact=True).fill("Synthetic runner")
            form.get_by_label("Approval reason",exact=True).fill("Reviewed this candidate and its missing-history limitations")
            with page.expect_response(api+"/approval") as response:
                form.get_by_role("button",name="Approve exact allocation",exact=True).press("Enter")
            assert response.value.status==200,response.value.text()
            approved=page.request.get(api).json()["current"]
            expect(page.locator("#schedule-record")).to_have_attribute("data-version",approved["version_id"])
            assert approved["result"]["lifecycle_status"]=="ACTIVE"
            for width in (1280,375):
                page.set_viewport_size({"width":width,"height":900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path=str(tmp_path/f"scheduling-{width}.png"),full_page=True)
            page.goto(base+"/scheduling?week="+week+"&version="+original["version_id"])
            expect(page.locator("#schedule-record")).to_have_attribute("data-version",original["version_id"])
            assert page.locator("#schedule-editor,#schedule-approval").count()==0
            assert not errors
            assert failed==[422,409]
            assert all("Failed to load resource" in message and any(str(status) in message for status in (422,409)) for message in console)

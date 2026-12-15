"""The single-page app in a real browser: every action happens in place, with no page loads."""
from contextlib import contextmanager
from datetime import date, timedelta
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest

from conftest import seed_weeks


@contextmanager
def serve(path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port, fd = listener.getsockname()[1], listener.fileno()
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--fd", str(fd), "--log-level", "warning"],
            cwd=Path(__file__).resolve().parents[1], pass_fds=(fd,),
            env={"PLAN_DB_PATH": str(path), "COACH_AUTOSYNC": "0", "HOME": str(path.parent), "PYTHONDONTWRITEBYTECODE": "1",
                 "RUNS_GARMIN_OFFLINE": "1", "PATH": os.environ.get("PATH", ""),
                 **({"COACH_PASSWORD_HASH": os.environ["COACH_PASSWORD_HASH"]} if "COACH_PASSWORD_HASH" in os.environ else {})})
        try:
            for _ in range(500):
                try:
                    urlopen(f"http://127.0.0.1:{port}/health", timeout=1).close()
                    break
                except OSError:
                    assert server.poll() is None, "Uvicorn exited before serving /health"
                    time.sleep(0.02)
            yield port
        finally:
            server.terminate()
            server.wait(timeout=5)


def test_goal_week_editing_and_check_in_all_happen_in_place(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("The browser test requires Chrome on the runner")
        pytest.skip("Put Chrome or Chromium on PATH to run the browser test")
    from playwright.sync_api import expect, sync_playwright

    today = date.today()
    monday = today - timedelta(days=today.weekday())
    race = monday + timedelta(weeks=15, days=6)
    seed_weeks(tmp_path / "plan.sqlite3", today)
    with serve(tmp_path / "plan.sqlite3") as port, sync_playwright() as driver, driver.chromium.launch(executable_path=chrome) as browser:
        for host in ("127.0.0.1",):
            page = browser.new_page()
            problems, loads = [], []
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.on("console", lambda message: problems.append(message.text) if message.type == "error" else None)
            page.on("request", lambda request: loads.append(request.url) if request.is_navigation_request() else None)
            page.goto(f"http://{host}:{port}/")
            expect(page.locator("h1")).to_have_text("Set your marathon goal")
            page.fill("form[data-form=race] input[name=name]", "Test marathon")
            page.fill("form[data-form=race] input[name=race_date]", race.isoformat())
            page.fill("form[data-form=race] input[name=goal]", "3:30:00")
            page.check("form[data-form=race] input[value=aggressive]")
            page.click("text=Create plan")
            expect(page.locator("h1")).to_have_text("What to run this week")
            expect(page.locator("#race-name")).to_have_text("Test marathon")

            # Look at next week (every day still ahead) and say how much is possible.
            page.click("text=Later →")
            expect(page.locator(".weekhead h2")).to_have_text("Week 2 of 16")
            standard = page.locator(".session").count()
            page.click("summary:has-text('How much can you train')")
            page.locator("input[name=days][value='1']").uncheck()
            page.select_option("select[name=runs]", "3")
            page.click("text=Rebuild this week")
            expect(page.locator(".toast").last).to_have_text("Week rebuilt around what you can do.")
            expect(page.locator(".weekhead")).to_contain_text("Adjusted")
            expect(page.locator(".session:not(.strength)")).to_have_count(3)
            expect(page.locator(".day").nth(1)).to_contain_text("Not available")

            # Open a session: full workout, tick it off with a feel, download for the watch.
            page.locator(".session.long").click()
            expect(page.locator("dialog h2")).to_have_text("Long run")
            expect(page.locator("dialog")).to_contain_text("GARMIN/NewFiles")
            with page.expect_download() as download:
                page.click("text=Download workout file")
            assert download.value.suggested_filename.endswith(".fit")
            page.check("dialog input[name=status][value=done]")
            page.check("dialog input[name=feel][value=hard]")
            page.click("dialog form[data-form=status] button")
            expect(page.locator(".session.long")).to_contain_text("Done ticked off · felt hard")

            # Change a run, then drag it to another day.
            page.locator(".session.easy").first.click()
            page.select_option("dialog select[name=kind]", "intervals")
            page.fill("dialog input[name=km]", "9")
            page.click("text=Change this run")
            expect(page.locator(".session.hard", has_text="Intervals")).to_contain_text("Edited")
            source = page.locator(".session", has_text="Intervals")
            was_on = source.locator("xpath=ancestor::li").get_attribute("data-date")
            free = page.locator(".day", has_text="Rest").last.get_attribute("data-date")   # near the bottom, in view with the source
            assert free != was_on
            target = page.locator(f'.day[data-date="{free}"]')
            source.drag_to(target)
            expect(target).to_contain_text("Intervals")
            expect(page.locator(".toast").last).to_have_text("Moved.")

            # Back to the standard week, then check in on this week.
            page.click("text=Back to the standard week")
            expect(page.locator(".session")).to_have_count(standard)
            expect(page.locator(".weekhead")).not_to_contain_text("Adjusted")
            page.click(".weeknav >> text=This week")
            expect(page.locator(".weekhead h2")).to_have_text("Week 1 of 16")
            page.click("text=Check in:")
            page.check("dialog input[value=niggle]")
            page.fill("dialog input[name=to]", (monday + timedelta(days=6)).isoformat())   # for the rest of the week
            page.fill("dialog textarea[name=note]", "left calf")
            page.click("text=Save check-in")
            expect(page.locator(".banner", has_text="left calf")).to_contain_text("Niggle")
            expect(page.locator(".session.hard")).to_have_count(0)
            page.click(".banner >> text=Remove")
            expect(page.locator(".banner", has_text="left calf")).to_have_count(0)

            # The other tabs draw from the same data without reloading.
            page.click("#tabs >> text=Plan")
            expect(page.locator("table.compare")).to_contain_text("A 3:30 marathoner")
            expect(page.locator("tr.link")).to_have_count(16)
            page.click("#tabs >> text=Progress")
            expect(page.locator("h1")).to_have_text("Progress")
            expect(page.locator("main")).to_contain_text("Personal bests")
            page.click("#tabs >> text=Settings")
            expect(page.locator("form[data-form=race] input[name=goal]").first).to_have_value("3:30:00")
            page.fill("form[data-form=event] input[name=date]", (monday + timedelta(weeks=8, days=6)).isoformat())
            page.click("text=Add race")
            expect(page.locator(".toast").last).to_have_text("Tune-up race saved.")
            page.click("#tabs >> text=Plan")
            expect(page.locator("tr.link", has_text="Half marathon")).to_have_count(1)
            assert not problems, problems
            assert len(loads) == 1, loads          # one page load; everything after was in place
            page.close()

        # The same app reached as "localhost" can change things too (the origin check allows its own pages).
        page = browser.new_page()
        page.goto(f"http://localhost:{port}/")
        expect(page.locator("#race-name")).to_have_text("Test marathon")
        page.click("text=Check in:")
        page.check("dialog input[value=tired]")
        page.click("text=Save check-in")
        expect(page.locator(".toast").last).to_have_text("Checked in. The coming days are adjusted.")
        page.close()


def test_hosted_sign_in_and_out_in_a_browser(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("The browser test requires Chrome on the runner")
        pytest.skip("Put Chrome or Chromium on PATH to run the browser test")
    from playwright.sync_api import expect, sync_playwright
    from coach import auth

    os.environ["COACH_PASSWORD_HASH"] = auth.hash_password("correct horse battery staple")
    try:
        with serve(tmp_path / "plan.sqlite3") as port, sync_playwright() as driver, \
                driver.chromium.launch(executable_path=chrome) as browser:
            page = browser.new_page()
            problems = []
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.goto(f"http://127.0.0.1:{port}/")
            expect(page.locator("h1")).to_have_text("Sign in")
            expect(page.locator("#tabs")).to_be_hidden()
            page.fill("input[name=password]", "not the password")
            page.click("text=Sign in >> nth=-1")
            expect(page.locator(".toast.error")).to_have_text("That password is not right.")
            page.fill("input[name=password]", "correct horse battery staple")
            page.click("button:has-text('Sign in')")
            expect(page.locator("h1")).to_have_text("Set your marathon goal")
            page.reload()                                                  # the session survives a reload
            expect(page.locator("h1")).to_have_text("Set your marathon goal")
            assert not problems, problems
    finally:
        del os.environ["COACH_PASSWORD_HASH"]


def test_a_change_on_one_device_appears_on_another_without_reloading(tmp_path):
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        if os.environ.get("GITHUB_ACTIONS"):
            pytest.fail("The browser test requires Chrome on the runner")
        pytest.skip("Put Chrome or Chromium on PATH to run the browser test")
    from playwright.sync_api import expect, sync_playwright

    today = date.today()
    race = today - timedelta(days=today.weekday()) + timedelta(weeks=15, days=6)
    seed_weeks(tmp_path / "plan.sqlite3", today)
    with serve(tmp_path / "plan.sqlite3") as port, sync_playwright() as driver, driver.chromium.launch(executable_path=chrome) as browser:
        phone, laptop = browser.new_page(), browser.new_page()
        loads = []
        laptop.on("request", lambda request: loads.append(request.url) if request.is_navigation_request() else None)
        phone.goto(f"http://127.0.0.1:{port}/")
        phone.fill("form[data-form=race] input[name=name]", "Live test")
        phone.fill("form[data-form=race] input[name=race_date]", race.isoformat())
        phone.fill("form[data-form=race] input[name=goal]", "3:30:00")
        phone.click("text=Create plan")
        expect(phone.locator("h1")).to_have_text("What to run this week")
        laptop.goto(f"http://127.0.0.1:{port}/")
        expect(laptop.locator("#race-name")).to_have_text("Live test")
        laptop.wait_for_timeout(500)                                          # live connection open
        phone.click("text=Check in:")
        phone.check("dialog input[value=niggle]")
        phone.fill("dialog textarea[name=note]", "pushed from the phone")
        phone.click("text=Save check-in")
        expect(laptop.locator(".banner", has_text="pushed from the phone")).to_be_visible(timeout=8000)
        assert len(loads) == 1, loads                                          # the laptop never reloaded

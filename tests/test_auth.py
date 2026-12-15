"""Hosted mode: one password, a session cookie, rate limits, host and origin checks, security headers."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import app
from coach import api, auth, db as store, strava_sync
from test_app import GOAL, MONDAY, ok, refused, server, today       # noqa: F401  (fixtures)

PASSWORD = "correct horse battery staple"
PUBLIC = "https://plan.example.org"


def test_password_hash_round_trip_and_rejects_bad_input():
    stored = auth.hash_password(PASSWORD)
    scheme, n, r, p, salt, key = stored.split("$")
    assert (scheme, n, r, p) == ("scrypt", str(2 ** 15), "8", "3") and PASSWORD not in stored
    assert auth.verify_password(PASSWORD, stored) and not auth.verify_password(PASSWORD + "!", stored)
    assert auth.hash_password(PASSWORD) != stored                        # fresh salt every time
    for broken in ("", "plain", "bcrypt$1$2$3$4$5", "scrypt$x$8$3$AAAA$AAAA", stored[:-4]):
        assert not auth.verify_password(PASSWORD, broken)
    with pytest.raises(ValueError, match="at least 12"):
        auth.hash_password("short")


def test_attempts_are_limited_per_address_and_overall():
    attempts = auth.Attempts()
    for _ in range(auth.ATTEMPTS_PER_ADDRESS):
        assert attempts.wait_seconds("a", now=100.0) == 0
        attempts.failed("a", now=100.0)
    assert attempts.wait_seconds("a", now=100.0) > 0 and attempts.wait_seconds("b", now=100.0) == 0
    assert attempts.wait_seconds("a", now=100.0 + auth.WINDOW_S + 1) == 0
    many = auth.Attempts()
    for i in range(auth.ATTEMPTS_OVERALL):
        many.failed(f"address-{i}", now=50.0)
    assert many.wait_seconds("someone-new", now=50.0) > 0


def test_sessions_expire_and_end(plan_db, monkeypatch):
    with store.connect(plan_db) as db:
        token = auth.create_session(db)
        assert auth.valid_session(db, token) and not auth.valid_session(db, token + "x") and not auth.valid_session(db, "")
        stored = db.execute("SELECT token_hash FROM auth_sessions").fetchone()[0]
        assert token not in stored and len(stored) == 64                 # only a hash is kept
        later = datetime.now(timezone.utc) + timedelta(days=auth.SESSION_DAYS + 1)
        monkeypatch.setattr(auth, "_now", lambda: later)
        assert not auth.valid_session(db, token)
        monkeypatch.undo()
        auth.end_session(db, token)
        assert not auth.valid_session(db, token)


@pytest.fixture
def hosted(plan_db, today, monkeypatch, tmp_path):
    monkeypatch.setenv("COACH_PASSWORD_HASH", auth.hash_password(PASSWORD))
    monkeypatch.setenv("COACH_PUBLIC_URL", PUBLIC)
    monkeypatch.setenv("COACH_TOKEN_DIR", str(tmp_path / "tokens"))
    monkeypatch.setattr(api, "_attempts", auth.Attempts())
    return plan_db


async def hosted_client():
    async with app.app.router.lifespan_context(app.app):
        return None


@pytest.mark.anyio
async def test_hosted_app_needs_a_session_for_everything_but_the_shell(hosted):
    async with app.app.router.lifespan_context(app.app):
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url=PUBLIC, headers={"Origin": PUBLIC}) as client:
            page = await client.get("/")
            assert page.status_code == 200 and "manifest.webmanifest" in page.text
            assert page.headers["strict-transport-security"] == "max-age=31536000"
            csp = page.headers["content-security-policy"]
            assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-eval" not in csp
            assert page.headers["x-content-type-options"] == "nosniff"
            assert (await client.get("/static/app.js")).status_code == 200
            assert (await client.get("/health")).json() == {"status": "ok"}
            assert (await client.get("/api/session")).json() == {"enabled": True, "signed_in": False}
            for method, path in (("GET", "/api/state"), ("GET", "/api/progress"), ("POST", "/api/races"),
                                 ("GET", "/strava/connect"), ("GET", "/api/sessions/s1/workout.fit")):
                reply = await client.request(method, path, json=GOAL if method == "POST" else None)
                assert reply.status_code == 401 and reply.json()["sign_in"], path
            await refused(client.post("/api/session", json={"password": "wrong password!"}), "not right", 401)
            signed = await client.post("/api/session", json={"password": PASSWORD})
            assert signed.status_code == 200
            cookie = signed.headers["set-cookie"]
            assert cookie.startswith("__Host-session=") and all(f in cookie for f in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"))
            assert "Domain" not in cookie
            assert (await client.get("/api/session")).json() == {"enabled": True, "signed_in": True}
            await ok(client.post("/api/races", json=GOAL))
            state = (await client.get("/api/state")).json()
            assert state["auth"] == {"enabled": True} and state["race"]["name"] == GOAL["name"]
            away = (await client.get("/strava/connect")).headers["location"]
            assert "/strava/connect" not in away                         # no Strava client set: back to settings
            await ok(client.delete("/api/session"))
            assert (await client.get("/api/state")).status_code == 401


@pytest.mark.anyio
async def test_sign_in_is_rate_limited(hosted):
    async with app.app.router.lifespan_context(app.app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url=PUBLIC,
                                     headers={"Origin": PUBLIC}) as client:
            for _ in range(auth.ATTEMPTS_PER_ADDRESS):
                await refused(client.post("/api/session", json={"password": "not it at all"}), "not right", 401)
            await refused(client.post("/api/session", json={"password": PASSWORD}), "Too many attempts", 429)


@pytest.mark.anyio
async def test_hosted_address_rules(hosted, monkeypatch):
    monkeypatch.setenv("STRAVA_CLIENT_ID", "123")
    monkeypatch.setenv("STRAVA_CLIENT_SECRET", "synthetic")
    async with app.app.router.lifespan_context(app.app):
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as client:
            # Behind a proxy the app may see plain http; the public origin is still accepted for writes.
            assert (await client.post("/api/session", json={"password": PASSWORD},
                                      headers={"Origin": PUBLIC, "Sec-Fetch-Site": "same-origin"})).status_code == 200
            assert (await client.post("/api/session", json={"password": PASSWORD},
                                      headers={"Origin": "https://evil.example"})).status_code == 403
            away = (await client.get("/strava/connect")).headers["location"]
            assert "redirect_uri=https%3A%2F%2Fplan.example.org%2Fstrava%2Fcallback" in away
        async with httpx.AsyncClient(transport=transport, base_url="https://evil.example") as stranger:
            assert (await stranger.get("/api/session")).status_code == 400
            assert (await stranger.get("/health")).status_code == 200     # platform health checks use other host names
    assert strava_sync._grant_path({"STRAVA_CLIENT_ID": "123"}).parent.name == "tokens"


@pytest.mark.anyio
async def test_on_your_own_computer_there_is_no_sign_in(plan_db, today):
    async with server() as client:
        assert (await client.get("/api/session")).json() == {"enabled": False, "signed_in": True}
        assert (await client.get("/api/state")).status_code == 200
        assert "strict-transport-security" not in (await client.get("/")).headers

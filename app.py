"""The marathon plan: one local FastAPI process serving a JSON API and a single-page app."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from coach import auth, db as store
from coach import live
from coach.api import STATIC, router, sync_on_schedule


@asynccontextmanager
async def lifespan(app):
    # On a public address the app must have a password: refuse to start rather than serve your data openly.
    if os.environ.get("COACH_PUBLIC_URL", "").strip() and not auth.enabled() and os.environ.get("COACH_ALLOW_NO_PASSWORD") != "1":
        raise RuntimeError("COACH_PUBLIC_URL is set but COACH_PASSWORD_HASH is not. Set a password: python3 -m coach.auth")
    app.state.plan_db = Path(os.environ.get("PLAN_DB_PATH", "plan.sqlite3"))
    schedule = asyncio.create_task(sync_on_schedule(app.state.plan_db))
    try:
        yield
    finally:
        schedule.cancel()


app = FastAPI(lifespan=lifespan, title="Marathon plan")
app.include_router(router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# Pages and scripts come only from this app. Style attributes are used for chart bar heights.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
OPEN_PATHS = ("/", "/health", "/favicon.ico", "/api/session")


def public_origin():
    """The hosted address, e.g. https://plan.example.com, from COACH_PUBLIC_URL (empty on your own computer)."""
    url = urlsplit(os.environ.get("COACH_PUBLIC_URL", "").strip())
    return f"{url.scheme}://{url.netloc}" if url.scheme and url.netloc else ""


def allowed_hosts():
    hosts = {"127.0.0.1", "localhost"}
    hosts.update(h.strip().lower() for h in os.environ.get("COACH_ALLOWED_HOSTS", "").split(",") if h.strip())
    if public_origin():
        hosts.add(urlsplit(public_origin()).hostname)
    return hosts


def needs_sign_in(path):
    return auth.enabled() and path not in OPEN_PATHS and not path.startswith("/static/")


@app.middleware("http")
async def sign_in_required(request: Request, call_next):
    """Hosted with a password set: everything except the page shell and the sign-in endpoint needs a session."""
    renewed = None
    if needs_sign_in(request.url.path):
        token = request.cookies.get(auth.COOKIE)
        with store.connect(app.state.plan_db) as db:
            signed_in = auth.valid_session(db, token)
            if signed_in and auth.renew_session(db, token):
                renewed = token
        if not signed_in:
            return JSONResponse({"detail": "Sign in to continue.", "sign_in": True}, status_code=401)
    response = await call_next(request)
    if renewed:   # used regularly, you stay signed in; untouched for 30 days, you sign in again
        response.headers.append("Set-Cookie", auth.cookie_header(renewed))
    return response


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Only this app's own pages may change anything (blocks cross-site requests)."""
    host = (request.headers.get("host", "").rsplit(":", 1)[0] if not request.headers.get("host", "").startswith("[")
            else request.headers.get("host", "")).lower()
    if host not in allowed_hosts() and request.url.path != "/health":
        return JSONResponse({"detail": "Unknown host."}, status_code=400)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        expected = {f"{request.url.scheme}://{request.headers.get('host', '')}"} | ({public_origin()} - {""})
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site")
        if origin is None and request.headers.get("referer"):
            url = urlsplit(request.headers["referer"])
            origin = f"{url.scheme}://{url.netloc}"
        # A browser states where a request came from in Sec-Fetch-Site, which page scripts cannot forge.
        allowed = site == "same-origin" if site else origin is None or origin in expected
        if not allowed or not (origin is None or origin == "null" or origin in expected):
            return JSONResponse({"detail": "This request did not come from the app."}, status_code=403)
    response = await call_next(request)
    if request.method not in ("GET", "HEAD", "OPTIONS") and response.status_code < 400 \
            and request.url.path not in ("/api/session", "/api/sync"):
        live.changed("edit")          # other open pages (another device) redraw
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=(), payment=()"
    if request.url.scheme == "https" or public_origin().startswith("https://"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.exception_handler(OSError)
@app.exception_handler(sqlite3.Error)
async def storage_error(request, exc):
    return JSONResponse({"detail": "The plan database is unavailable. Check the file and its permissions."}, status_code=503)


@app.get("/health")
def health():
    try:
        with store.connect(app.state.plan_db) as db:
            db.execute("SELECT 1").fetchone()
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="SQLite is unavailable.") from None
    return {"status": "ok"}

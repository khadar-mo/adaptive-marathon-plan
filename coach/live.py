"""Tell open pages when something changes, so they redraw without being asked.

The server keeps a change counter. Anything that alters your plan or runs (a sync finishing, an
edit from another device) moves it on, and every open page holds a Server-Sent Events connection
that is told the moment it moves. One process serves the app, so an in-memory counter is enough.
"""
import asyncio
import json
import threading
import time

_lock = threading.Lock()
_state = {"version": 0, "reason": "start", "detail": "", "added": 0}
POLL_S = 1.0          # how often an open connection looks at the counter (in memory, no database)
HEARTBEAT_S = 20.0    # a comment line now and then keeps proxies from closing a quiet connection
MAX_AGE_S = 30 * 60   # connections end after half an hour and the browser reconnects by itself


def changed(reason, detail="", added=0):
    """Something changed: tell every open page."""
    with _lock:
        _state.update(version=_state["version"] + 1, reason=reason, detail=detail, added=added)


def current():
    with _lock:
        return dict(_state)


def _event(name, data):
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


async def stream(is_disconnected, *, poll=POLL_S, heartbeat=HEARTBEAT_S, max_age=MAX_AGE_S, clock=time.monotonic):
    """Server-Sent Events: a `hello` with the current version, then a `changed` event whenever it moves."""
    seen = current()["version"]
    opened = beat = clock()
    yield "retry: 5000\n\n"
    yield _event("hello", {"version": seen})
    while clock() - opened < max_age and not await is_disconnected():
        await asyncio.sleep(poll)
        now = current()
        if now["version"] != seen:
            seen = now["version"]
            beat = clock()
            yield _event("changed", now)
        elif clock() - beat >= heartbeat:
            beat = clock()
            yield ": still here\n\n"

"""Strict local planner APIs and inspectable runner decisions."""
import json

from fastapi import APIRouter, HTTPException, Request

from availability_web import invalid, reject_constant, unique_object
import planner

router = APIRouter()


def call(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except planner.Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    except (KeyError, LookupError) as exc:
        raise HTTPException(404, str(exc)) from None
    except (ValueError, OverflowError) as exc:
        invalid(exc)


@router.post("/api/planner/weeks/{week}/events")
async def submit(request: Request, week: str):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 256 * 1024:
            raise HTTPException(413, "Planner submissions are limited to 256 KiB.")
    try:
        raw = json.loads(body, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Use valid finite JSON with unique field names.") from None
    result = call(planner.save, request.app.state.store, week, raw)
    return {**result, "html_url": f"/planner?week={week}",
            "version_url": f"/api/planner/weeks/{week}/versions/{result['record']['version_id']}"}


@router.get("/api/planner/weeks/{week}")
def current(request: Request, week: str):
    return call(planner.read, request.app.state.store, week)


@router.get("/api/planner/weeks/{week}/versions/{identity}")
def version(request: Request, week: str, identity: str):
    result = call(planner.read, request.app.state.store, week, identity)
    if result is None:
        raise HTTPException(404, "Planner revision not found in this week.")
    return result


@router.get("/api/planner/weeks/{week}/versions/{identity}/replay")
def replay(request: Request, week: str, identity: str):
    return call(planner.replay, request.app.state.store, week, identity)

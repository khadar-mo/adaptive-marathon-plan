"""Local API and runner workflow for prospective personal forecast evaluation."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from fitness_web import call
import fm_snapshots
import forecast_protocol
import personal_forecast
import personal_forecast_views
import runner_settings
import workload_inputs as wi

router = APIRouter()


class Benchmark(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    snapshot_id: wi.Hash
    benchmark: str = Field(min_length=1, max_length=220)
    scheduled_start: str
    goal_version: wi.Hash | None = None


@router.get("/api/personal-forecast")
def report(request: Request, protocol_id: str | None = None, as_of: str | None = None):
    return call(personal_forecast.read, request.app.state.store, protocol_id=protocol_id, as_of=as_of)


@router.post("/api/personal-forecast/protocols")
def register(request: Request, protocol: forecast_protocol.Protocol):
    return call(personal_forecast.register, request.app.state.store, protocol)


@router.post("/api/personal-forecast/protocols/{identity}/benchmarks")
def benchmark(request: Request, identity: str, submission: Benchmark):
    return call(personal_forecast.enroll, request.app.state.store, identity, **submission.model_dump())


@router.post("/api/personal-forecast/protocols/{identity}/calibration")
def calibration(request: Request, identity: str):
    return call(personal_forecast.lock_phase, request.app.state.store, identity, "CALIBRATION")


@router.post("/api/personal-forecast/protocols/{identity}/verification")
def verification(request: Request, identity: str):
    return call(personal_forecast.lock_phase, request.app.state.store, identity, "VERIFICATION")


@router.get("/personal-forecast", response_class=HTMLResponse)
def page(request: Request, protocol_id: str | None = None, as_of: str | None = None):
    store = request.app.state.store
    state = report(request, protocol_id, as_of)
    snapshots = [s for s in fm_snapshots.history(store) if s["kind"] == fm_snapshots.AS_KNOWN]
    with store.history() as db:
        goal = runner_settings.read_record(db, "goal", as_of=personal_forecast.cutoff(as_of))
    return personal_forecast_views.page(state, snapshots, goal, as_of)

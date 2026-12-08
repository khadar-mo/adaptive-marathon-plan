"""Full prospective series using real FIT bytes, imported and attested through the application."""
from datetime import datetime, timedelta, timezone
from html import unescape
import re
from urllib.parse import parse_qs, urlsplit

import pytest

import availability
import canonical
from demo_recordings import convert_datetime_to_timestamp
import runner_settings
import storage
import workload_inputs as wi
from test_fit_import import upload
from test_fitness import steady
from test_imports import history, server
from test_validation import current, whole

pytestmark = pytest.mark.anyio
API = "/api/personal-forecast"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Clock:
    def __init__(self):
        self.set(1)

    def set(self, day, hour=8):
        self.value = datetime(2027, 3, day, hour, tzinfo=timezone.utc)

    def now(self):
        self.value += timedelta(microseconds=1)
        return self.value.isoformat(timespec="microseconds")


@pytest.fixture
def clock(monkeypatch):
    value = Clock()
    for module, name in ((wi, "now"), (storage, "now"), (availability, "now"), (runner_settings, "now"), (canonical, "knowledge_time")):
        monkeypatch.setattr(module, name, value.now)
    return value


def settings(snapshot_id, **options):
    return {"name": "Prospective evaluation", "snapshot_id": snapshot_id, "previous_protocol": None,
            "method": "LAST_COMPARABLE", "target_distance_m": "42195", "outcome_category": "VERIFIED_TEST",
            "horizon_min_s": "3600", "horizon_max_s": "345600", "calibration_n": 2, "verification_n": 2,
            "nominal_coverage": "0.6", "required_coverage": "1", "max_mae_s": "10", **options}


async def post(client, url, data=None):
    result = await client.post(url, json=data or {})
    assert result.status_code == 200, result.text
    return result.json()


async def attested_workout(client, clock, day, owner, duration, distance, category="VERIFIED_TEST"):
    start = datetime(2027, 3, day, 8, tzinfo=timezone.utc)
    clock.set(day, 14)
    raw = steady(owner, distance=distance, elapsed=duration, start=convert_datetime_to_timestamp(start))
    await upload(client, (f"test-{owner}.fit", raw))
    first = await current(client)
    obs = await whole(client, first, owner)
    ref = obs["ref"]
    route = f"/api/activities/{owner}/efforts/{ref['version_id']}/{ref['candidate_id']}/context"
    await post(client, route, {"category": category, "protocol": "Timed rested measured course",
         "maximal_confirmed": True, "actor": "Synthetic runner", "note": "Synthetic observed trial",
         "qualification": {"maximality": "CONFIRMED", "rest_state": "RESTED",
            **({"race_distance_verification":"ATTESTED","race_time_verification":"ATTESTED"} if category == "RACE" else {}),
            "evidence_refs": [{"kind": "athlete_attestation", "reference": f"Test {owner}", "method": "Runner declaration"}]}})
    captured = await current(client)
    return captured, await whole(client, captured, owner)


@pytest.mark.parametrize(("should_pass", "coverage_miss"), [(True,False), (False,False), (False,True)], ids=["True","False","coverage"])
async def test_registered_benchmarks_to_goal_and_frozen_corrections(history, clock, should_pass, coverage_miss, monkeypatch):
    import app
    import source_receipts

    race_protocol = should_pass or coverage_miss
    distance = 42195 if race_protocol else 1000
    initial = 9000 if race_protocol else 300
    async with server() as client:
        empty = (await client.get(API)).json()
        assert empty["status"] == "NO_PROTOCOL" and empty["cases"] == []
        category = "RACE" if race_protocol else "VERIFIED_TEST"
        training_category = "VERIFIED_TEST" if coverage_miss else category
        snap, anchor = await attested_workout(client, clock, 1, 1, initial, distance, training_category)
        initial_source = anchor["observation_id"]
        cfg = settings(snap["id"], target_distance_m=str(distance), outcome_category=category)
        if coverage_miss:
            cfg.update(method="RIEGEL",source_category="VERIFIED_TEST",source_distance_m=str(distance),max_mae_s="25",required_coverage="0.75")
        elif not race_protocol:
            cfg.update(method="RIEGEL", source_distance_m="1000", source_category="VERIFIED_TEST", max_mae_s="9.99999999999999999999")
        proto = await post(client, API + "/protocols", cfg)
        assert await post(client, API + "/protocols", cfg) == proto
        base = API + "/protocols/" + proto["id"]
        assert (await client.post(base + "/calibration")).status_code == 409
        observations = []
        deltas = (10,20,10,30) if coverage_miss else (10,30,40,50)
        for i, (day, delta) in enumerate(zip((3,5,7,9), deltas)):
            clock.set(day - 1)
            req = {"snapshot_id": snap["id"], "benchmark": f"Scheduled trial {i}",
                   "scheduled_start": f"2027-03-{day:02d}T08:00:00Z"}
            if i == 0:
                assert (await client.post(base + "/benchmarks", json={**req, "scheduled_start": "2027-03-14T08:00:00Z"})).status_code == 422
            case = await post(client, base + "/benchmarks", req)
            assert (await post(client, base + "/benchmarks", req)) == case
            if i == 1:
                duplicate = await post(client,base+"/benchmarks",{**req,"benchmark":"Second registration of the same test"})
            purl = "/api/validation/predictions/" + case["prediction_id"]
            saved = (await client.get(purl)).json()
            assert saved["personal_validity"] == "NOT_VALIDATED"
            if coverage_miss:
                assert case["source_observation_id"] == initial_source
            elif not race_protocol:
                assert case["source_observation_id"] == anchor["observation_id"]
            snap, anchor = await attested_workout(client, clock, day, i + 2, initial + delta, distance, category)
            observations.append(anchor)
            out = await post(client, purl + "/outcomes", {"outcome_snapshot_id": snap["id"], "outcome_observation_id": anchor["observation_id"]})
            assert out["status"] == "QUALIFIED", out["reasons"]
            report = (await client.get(API)).json()
            row = next(r for r in report["cases"] if r["prediction_id"] == case["prediction_id"])
            assert row["status"] == "ELIGIBLE", row["reasons"]
            if i == 1:
                assert report["status"] == "READY_TO_FREEZE"
                await post(client,"/api/validation/predictions/"+duplicate["prediction_id"]+"/outcomes",
                           {"outcome_snapshot_id":snap["id"],"outcome_observation_id":anchor["observation_id"]})
                cal = await post(client, base + "/calibration")
                assert cal["interval"] == {"width_s": "20", "rank": 2, "n": 2, "nominal_coverage": "0.6"}
                assert await post(client, base + "/calibration") == cal
                fresh = await current(client)
                repeat = await post(client, purl + "/outcomes", {"outcome_snapshot_id":fresh["id"],"outcome_observation_id":anchor["observation_id"]})
                assert repeat["status"] == "QUALIFIED" and repeat["id"] != out["id"]
                reobserved = (await client.get(API)).json()
                assert reobserved["status"] == "VERIFYING" and reobserved["calibration"] == cal
                repeated_case = next(c for c in reobserved["cases"] if c["prediction_id"] == case["prediction_id"])
                assert repeated_case["evaluation_id"] == repeat["id"] and repeated_case["evaluated_at"] == out["created_at"]
                assert repeated_case["status"] == "ELIGIBLE"
                other = next(c for c in reobserved["cases"] if c["prediction_id"] == duplicate["prediction_id"])
                assert other["reasons"] == ["REPEATED_OUTCOME"]
        assert report["status"] == "READY_TO_EVALUATE"
        qual = await post(client, base + "/verification")
        assert qual["status"] == ("PASSED" if should_pass else "FAILED")
        assert qual["metrics"]["covered"] == (1 if coverage_miss else 2)
        assert qual["metrics"]["observed_coverage"] == ("1/2" if coverage_miss else "1")
        assert qual["metrics"]["method"]["exact"]["mae_s"] == ("20" if coverage_miss else "10")
        assert qual["metrics"]["method"]["exact"]["bias_s"] == ("-20" if coverage_miss else "-10")
        assert qual["metrics"]["baseline"]["exact"]["mae_s"] == ("15" if coverage_miss else "10")
        assert qual["metrics"]["baseline"]["exact"]["bias_s"] == ("-5" if coverage_miss else "-10")
        assert await post(client, base + "/verification") == qual
        clock.set(12)
        snap = await current(client)
        goal = (await client.get("/api/goal-forecast")).json()["goal"]
        goal_case = {"benchmark": "Marathon goal", "snapshot_id": snap["id"], "goal_version": goal["version_id"], "scheduled_start": "2027-03-14T08:00:00Z"}
        if not should_pass:
            rejected = await client.post(base + "/benchmarks", json=goal_case)
            assert rejected.status_code == (409 if coverage_miss else 422)
            assert (await client.get("/api/goal-forecast")).json()["status"] == "FORECAST_UNAVAILABLE"
            before_correction = clock.now()
            ref = observations[0]["ref"]
            route = f"/api/activities/{ref['activity_id']}/efforts/{ref['version_id']}/{ref['candidate_id']}/context"
            await post(client,route,{"category":"EASY_OR_UNKNOWN","actor":"Synthetic runner","note":"Corrected trial status"})
            corrected = (await client.get(API)).json()
            assert corrected["status"] == "STALE" and corrected["calibration"] == cal
            assert any("OUTCOME_EVIDENCE_CHANGED" in c["reasons"] for c in corrected["cases"])
            assert (await client.get(API,params={"as_of":before_correction})).json()["status"] == "FAILED"
            return
        assert (await client.post(base + "/benchmarks", json={**goal_case,"scheduled_start":"2027-03-13T08:00:00Z"})).status_code == 422
        target = await post(client, base + "/benchmarks", goal_case)
        raw_target_url = "/api/validation/predictions/" + target["prediction_id"]
        raw = (await client.get(raw_target_url)).json()
        at = clock.now()
        result = (await client.get("/api/goal-forecast", params={"at":at})).json()
        assert result["status"] == "QUALIFIED_FORECAST", result["qualification"]
        assert result["predicted_seconds"] == "9050" and result["gap_seconds"] == "-50"
        assert result["prediction_interval"]["lower_seconds"] == "9030" and result["prediction_interval"]["upper_seconds"] == "9070"
        assert result["fitness_validation"]["personal_prediction"] == "NOT_VALIDATED"
        assert result["success_probability"] is None and result["qualification"]["validation_record_id"] == qual["id"]
        assert "Evaluated interval: 9030–9070 s" in (await client.get("/goal-forecast")).text
        import estimators
        with monkeypatch.context() as installed:
            installed.setattr(estimators, "CODE_SHA256", "different-installed-model")
            assert (await client.get(API)).json()["status"] == "STALE"
            assert (await client.get("/api/goal-forecast")).json()["status"] == "FORECAST_UNAVAILABLE"
            assert (await client.get("/api/goal-forecast",params={"at":at})).json() == result
        earlier = (await client.get("/api/goal-forecast", params={"at": qual["created_at"]})).json()
        assert earlier["status"] == "FORECAST_UNAVAILABLE"
        # Newly captured fitness evidence leaves the exact original goal forecast
        # inspectable. Linking an already known workout excludes this target alone.
        clock.set(12, 12)
        later = await current(client)
        assert (await client.get("/api/goal-forecast")).json()["snapshot"]["id"] == snap["id"]
        assert (await client.get("/api/goal-forecast", params={"snapshot_id": later["id"]})).json()["status"] == "FORECAST_UNAVAILABLE"
        invalid = await post(client, raw_target_url + "/outcomes", {"outcome_snapshot_id": later["id"],
                                                                   "outcome_observation_id": observations[-1]["observation_id"]})
        assert invalid["status"] == "EXCLUDED"
        assert (await client.get(API)).json()["status"] == "PASSED"
        assert (await client.get("/api/goal-forecast")).json()["status"] == "FORECAST_UNAVAILABLE"
        assert (await client.get("/api/goal-forecast", params={"at":at})).json() == result
        # Another provider now establishes that two previously independent results
        # shared raw bytes. The current report detects this even before background refresh.
        clock.set(13)
        known = clock.now()
        with app.app.state.store.connect(write=True, create=True) as db:
            sha = observations[0]["ref"]["source_sha256"]
            db.execute("INSERT INTO activity_sources VALUES(?,?,?,?,?)", (4, "original", sha, "fit", known))
            source_receipts.observe_group(db, 4, known, {"basis":"SYNTHETIC_ALIAS","import_id":None,"issue_id":None,"review_event_ids":[]})
        revoked = (await client.get(API)).json()
        assert revoked["status"] == "STALE" and revoked["verification"] == qual
        assert any("REPEATED_OUTCOME" in c["reasons"] or "TRAIN_TEST_WORKOUT_OVERLAP" in c["reasons"] for c in revoked["cases"])
        assert (await client.get("/api/goal-forecast", params={"snapshot_id":snap["id"]})).json()["status"] == "FORECAST_UNAVAILABLE"
        assert (await client.get("/api/goal-forecast", params={"at":at})).json() == result
        assert (await client.get(raw_target_url)).json() == raw and (await client.get(raw_target_url + "/replay")).json()["status"] == "IDENTICAL"
        r = await client.post(base + "/benchmarks",json={**goal_case, "benchmark":"New candidate after duplicate discovery"})
        assert r.status_code == 409
        trial_protocol = await post(client,API+"/protocols",{**cfg,"previous_protocol":proto["id"],"outcome_category":"VERIFIED_TEST"})
        mismatch = await client.post(API+"/protocols/"+trial_protocol["id"]+"/benchmarks",json=goal_case)
        assert mismatch.status_code == 422 and "attested races" in mismatch.json()["detail"]
        assert (await client.get("/api/goal-forecast",params={"at":at})).json() == result
        superseded = await client.get("/personal-forecast", params={"protocol_id":proto["id"]})
        assert 'data-status="SUPERSEDED"' in superseded.text
        goal_href = unescape(re.search(r'<a href="([^"]+)">Goal forecast as issued',superseded.text).group(1))
        issued_page = await client.get(goal_href)
        assert 'QUALIFIED_FORECAST' in issued_page.text
        protocol_href = unescape(re.search(r'<a href="([^"]+)">Inspect the protocol</a>',issued_page.text).group(1))
        assert parse_qs(urlsplit(protocol_href).query) == {"protocol_id":[proto["id"]],"as_of":[target["created_at"]]}
        assert 'data-status="PASSED"' in (await client.get(protocol_href)).text


async def test_public_scores_apply_strict_acquisition_without_changing_frozen_evidence(history, clock):
    import app
    import fitness
    from prospective_evidence import audited_ledger
    import forecast_validation

    async with server() as client:
        await current(client)
        p = {"id":"p", "snapshot_id":"s", "kind":"PROSPECTIVE","distance_m":"1000","missing_data_regime":{},
               "forecast_horizon_seconds":"60","created_at":"2027-03-05T11:00:00.000000+00:00",
               "methods":{m:{"predicted_seconds":"100","method_version":"v"} for m in forecast_validation.METHODS}}
        e = {"id":"e","status":"QUALIFIED","reasons":[],"prediction_id":"p","outcome_workout_tokens":["local/2"],
             "outcome":{"provenance":{"category":"RACE"}},"observed_seconds":"101","actual_horizon_seconds":"60",
             "outcome_source_group":{"sources":[{"kind":"fit","first_source_evidence":{"known_at":"2027-03-05T10:00:00+00:00"}}]}}
        with app.app.state.store.connect(write=True, create=True) as db:
            snap = db.execute("SELECT id FROM fm_snapshots LIMIT 1").fetchone()[0]
            db.execute("INSERT INTO fm_predictions VALUES(?,?,?,?)", ("p",snap,clock.now(),fitness.pack(p)))
            db.execute("INSERT INTO fm_evaluations VALUES(?,?,?,?,?)", ("e","p",clock.now(),None,fitness.pack(e)))
        s, = (await client.get("/api/validation/backtest")).json()["strata"]
        assert s["metrics"]["LAST_COMPARABLE"]["n"] == 0
        assert "FORECAST_NOT_FROZEN_BEFORE_OUTCOME_ACQUISITION" in s["outcomes"][0]["exclusions"]
        assert (await client.get("/api/validation")).json()["evaluations"] == [e]
        historical = {"predictions":[{**p,"kind":"RETROSPECTIVE_AS_KNOWN_AT_T"}],"evaluations":[e]}
        assert audited_ledger(historical) == historical


async def test_protocol_input_scope_and_legacy_g6_upgrade(history, clock):
    import app
    import forecast_protocol
    from fractions import Fraction

    async with server() as client:
        first, _ = await attested_workout(client, clock, 1, 1, 1650, 5000)
        clock.set(2)
        old = await post(client, "/api/validation/predictions", {"snapshot_id":first["id"], "benchmark":"Pre-protocol",
                    "scheduled_start":"2027-03-03T08:00:00Z","distance_m":"5000"})
        before = (await client.get("/api/validation")).json()
        with app.app.state.store.history() as db:
            assert not wi.table(db, "personal_forecast_protocols")
        assert (await client.get(API)).json()["cases"] == []
        second, source = await attested_workout(client, clock, 3, 2, 300, 1000)
        cfg = settings(second["id"], method="RIEGEL",target_distance_m="5000",source_category="VERIFIED_TEST",source_distance_m="1000")
        for change in ({"method":"CS"}, {"horizon_min_s":"500000"}, {"nominal_coverage":"1"}, {"nominal_coverage":"0.95"},
                       {"verification_n":1}, {"max_mae_s":0.1}, {"calibration_n":True}, {"source_distance_m":None}):
            assert (await client.post(API + "/protocols",json={**cfg,**change})).status_code == 422
        p = await post(client, API + "/protocols",cfg)
        report = (await client.get(API)).json()
        assert report["cases"] == [] and before == (await client.get("/api/validation")).json()
        assert (await client.get("/api/validation/predictions/"+old["id"]+"/replay")).json()["status"] == "IDENTICAL"

        clock.set(4)
        case = await post(client, API + "/protocols/" + p["id"] + "/benchmarks", {"snapshot_id":second["id"],
                          "scheduled_start":"2027-03-05T08:00:00Z", "benchmark":"5 km from a 1 km trial"})
        saved = (await client.get("/api/validation/predictions/"+case["prediction_id"])).json()
        assert case["source_observation_id"] == source["observation_id"]
        assert saved["methods"]["LAST_COMPARABLE"]["predicted_seconds"] == "1650"
        assert float(saved["methods"]["RIEGEL"]["predicted_seconds"]) == pytest.approx(300 * 5 ** 1.06)
        assert (await client.get(API,params={"as_of":"2027-03-01T08:00:00Z"})).json()["status"] == "NO_PROTOCOL"
        assert (await client.get(API,params={"as_of":"2028-01-01T00:00:00Z"})).status_code == 422

    # Fractions with a large power-of-two denominator have many more decimal
    # places than the decimal length of the denominator.
    exact = Fraction(1, 2**80)
    assert Fraction(forecast_protocol.seconds(exact)) == exact


async def test_public_ledger_honors_earlier_acquisition_in_later_identity_group(history, clock):
    import hashlib
    import app
    import source_receipts
    from prospective_evidence import evaluation_audit

    async with server() as client:
        await attested_workout(client, clock, 1, 1, 300, 1000)
        # Received before the forecast, but its workout ends after the training cutoff.
        future = datetime(2027,3,6,8,tzinfo=timezone.utc)
        earlier_raw = steady(2,distance=1000,elapsed=315,start=convert_datetime_to_timestamp(future))
        sha = hashlib.sha256(earlier_raw).hexdigest()
        await upload(client,("other-recording.fit",earlier_raw))
        clock.set(2)
        snap = await current(client)
        source = await whole(client,snap,1)
        prediction = await post(client,"/api/validation/predictions",{"snapshot_id":snap["id"],"benchmark":"Timed trial",
            "scheduled_start":"2027-03-03T08:00:00Z","distance_m":"1000","riegel_observation_id":source["observation_id"]})
        assert all("raw/"+sha not in group for group in prediction["training_workout_tokens"])
        observed, trial = await attested_workout(client,clock,3,3,310,1000)
        saved = await post(client,"/api/validation/predictions/"+prediction["id"]+"/outcomes",
                           {"outcome_snapshot_id":observed["id"],"outcome_observation_id":trial["observation_id"]})
        assert saved["status"] == "QUALIFIED" and evaluation_audit(prediction,saved)["status"] == "QUALIFIED"
        def count(report):
            return report["strata"][0]["metrics"]["LAST_COMPARABLE"]["n"]
        assert count((await client.get("/api/validation/backtest")).json()) == 1
        clock.set(4)
        at=clock.now()
        with app.app.state.store.connect(write=True,create=True) as db:
            db.execute("INSERT INTO activity_sources VALUES(?,?,?,?,?)",(3,"original",sha,"fit",at))
            source_receipts.observe_group(db,3,at,{"basis":"SYNTHETIC_ALIAS","import_id":None,"issue_id":None,"review_event_ids":[]})
        revised, = await post(client,"/api/validation/audit")
        assert revised["status"] == "QUALIFIED" and revised["previous_id"] == saved["id"]
        assert revised["identity_evidence"] and revised["outcome_source_group"] == saved["outcome_source_group"]
        scored = (await client.get("/api/validation/backtest")).json()
        assert count(scored) == 0
        assert "FORECAST_NOT_FROZEN_BEFORE_OUTCOME_ACQUISITION" in scored["strata"][0]["outcomes"][0]["exclusions"]
        assert (await client.get("/api/validation")).json()["evaluations"][-1] == saved
        assert evaluation_audit(prediction,saved)["status"] == "QUALIFIED"

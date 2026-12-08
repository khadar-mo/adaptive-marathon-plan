"""Joined audit assertions supplement earlier module-specific calculation tests."""
import json

import pytest

import app
import audit_provenance
import fm_snapshots
from test_imports import history, server
from test_outcomes import setup, API, AUDIT, BASE, WEEK

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_as_of_filters_server_record_time_and_read_only_legacy_provenance(history):
    async with server() as client:
        plan, snapshot, body = await setup(client)
        with app.app.state.store.connect(write=True) as db:
            db.execute("DROP TABLE computation_provenance")  # genuine absence on an older-format store
        before = (await client.get(AUDIT, params={"version": plan["version_id"]})).json()
        original = before["original_computation"]["planner_revisions"][plan["version_id"]]
        assert original["status"] == "NOT_RECORDED" and original["code_sha256"] is None and original["elapsed_ns"] is None
        saved = (await client.post(API, json=body)).json()
        after = await client.get(AUDIT, params={"as_of": plan["created_at"]})
        assert after.status_code == 200, after.text
        assert after.json()["closeout"] is None and after.json()["plan_revision"] == plan["version_id"]
        assert (await client.get(AUDIT, params={"version": plan["version_id"]})).json() == before
        assert (await client.get(AUDIT, params={"version": saved["planner_revision"]["version_id"], "as_of": plan["created_at"]})).status_code == 404
        exported = await client.get(AUDIT + "/export", params={"version": saved["planner_revision"]["version_id"]})
        assert exported.headers["content-disposition"].startswith("attachment;")
        new = exported.json()["original_computation"]["outcome_closeouts"][saved["record"]["version_id"]]
        assert new["status"] == "RECORDED" and new["timing_is_candidate_hash_input"] is False
        assert original == exported.json()["original_computation"]["planner_revisions"][plan["version_id"]]
        assert (await client.get(AUDIT + "/replay")).json()["original_code_recording"] == "PARTLY_OR_NOT_RECORDED"
        assert (await client.get(AUDIT + "/export", params={"version": saved["planner_revision"]["version_id"]})).json() == exported.json()


async def test_metadata_and_closeout_rollback_together_and_retry_preserves_clock(history, monkeypatch):
    async with server() as client:
        plan, snapshot, body = await setup(client)
        def fail():
            raise RuntimeError("synthetic provenance write failure")
        with monkeypatch.context() as patch:
            patch.setattr(audit_provenance, "engine", fail)
            with pytest.raises(RuntimeError, match="provenance write failure"):
                await client.post(API, json=body)
        assert (await client.get(API)).json()["current"] is None
        assert (await client.get(BASE)).json()["current"] == plan
        saved = (await client.post(API, json=body)).json()
        identity = saved["planner_revision"]["version_id"]
        before = (await client.get(AUDIT, params={"version": identity})).json()
        assert (await client.post(API, json=body)).json()["record"] == saved["record"]
        assert (await client.get(AUDIT + "/replay")).json()["status"] == "IDENTICAL"
        assert (await client.get(AUDIT, params={"version": identity})).json() == before


async def test_joined_replay_never_masks_unavailable_snapshot_engine(history, monkeypatch):
    async with server() as client:
        await setup(client)
        load = fm_snapshots.load_snapshot
        def unavailable(store, identity, section=None):
            return {"status": "REQUIRES_RECORDED_CODE", "snapshot_id": identity} if section == "replay" else load(store, identity, section)
        monkeypatch.setattr(fm_snapshots, "load_snapshot", unavailable)
        result = (await client.get(AUDIT + "/replay")).json()
        assert result["status"] == "REQUIRES_RECORDED_CODE"
        assert result["replay_engine"]["role"] == "CURRENT_RECONSTRUCTION_ONLY"


async def test_empty_audit_does_not_create_store_and_strict_closeout_json(history, tmp_path):
    async with server() as client:
        assert (await client.get("/audit?week=" + WEEK)).status_code == 200
        assert (await client.get(API)).json()["current"] is None
        assert (await client.get(AUDIT)).status_code == 404
        assert not (tmp_path / "runs.sqlite3").exists()
        for body in (b'[]', b'{"confirm":true,"confirm":false}', b'{"value":NaN}'):
            assert (await client.post(API, content=body)).status_code == 422
        assert (await client.post(API, content=b"0" * (256 * 1024 + 1))).status_code == 413
        assert (await client.post(API, json={}, headers={"Origin": "https://elsewhere.invalid"})).status_code == 403

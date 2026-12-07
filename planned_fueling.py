"""Optional planned practice linked to exact prescriptions and completed reports."""
import json
from typing import Literal

from pydantic import Field, model_validator

import availability
from availability import digest, encoded
import context_data
import planner
import planner_snapshot
import taper
import workload_inputs as wi

VERSION = "planned-fueling-v1"
SCHEMA = """CREATE TABLE IF NOT EXISTS planned_fueling_versions (
 id TEXT PRIMARY KEY, record_id TEXT NOT NULL, week TEXT NOT NULL, revision INTEGER NOT NULL,
 created_at TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL, payload TEXT NOT NULL,
 UNIQUE(record_id,revision))"""


class Submission(planner.Event):
    plan_revision: planner.Hash
    practice_status: Literal["NOT_PLANNED", "OFFERED", "PLANNED", "COMPLETED", "UNKNOWN"]
    user_strategy: str | None = Field(None, max_length=8000)
    tolerance: str | None = Field(None, max_length=8000)
    tolerance_reported_at: str | None = None
    notes: str | None = Field(None, max_length=8000)
    completed_report_version: planner.Hash | None = None
    actual_snapshot_id: planner.Hash | None = None
    actual_activity_id: int | None = Field(None, ge=1, le=2**63 - 1)

    @model_validator(mode="after")
    def links(self):
        fields = (self.completed_report_version, self.actual_snapshot_id, self.actual_activity_id)
        if any(v is not None for v in fields) and not all(v is not None for v in fields):
            raise ValueError("A completion link needs the exact report, actual activity and snapshot.")
        if self.practice_status == "COMPLETED" and self.completed_report_version is None:
            raise ValueError("Completed practice needs a real completed-run report; planned practice is not completion.")
        if self.tolerance is not None and self.tolerance_reported_at is None:
            raise ValueError("Supply the timestamp of the optional tolerance report.")
        if self.tolerance_reported_at is not None:
            self.tolerance_reported_at = wi.utc(self.tolerance_reported_at)
        return self


def anchor(db, week, session_id, plan_revision):
    race = taper.policy(db, plan_revision)
    if race and race["weeks"][-1] == week and race["race_event"]["session_id"] == session_id:
        return {"kind": "MARATHON_EVENT", "week": week, "session_id": session_id,
                "session_version": race["version_id"], "plan_revision": plan_revision, "prescription": race["race_event"]}
    plan = planner.version(db, week, plan_revision)
    session = next((s for s in plan["sessions"] if s["session_id"] == session_id), None) if plan else None
    if not session or not (session["category"] == "LONG_RUN" or "MARATHON_SPECIFIC" in session["tags"] or any("MARATHON_SPECIFIC" in b.get("tags", []) for b in session["segments"])):
        raise ValueError("Fueling practice belongs to an exact long-run or marathon-specific prescription, or the separate marathon event.")
    return {"kind": "PLANNED_RUNNING_SESSION", "week": week, "session_id": session_id,
            "session_version": session["version_id"], "plan_revision": plan_revision, "prescription": session}


def current(db, record_id):
    row = db.execute("SELECT payload FROM planned_fueling_versions WHERE record_id=? ORDER BY revision DESC LIMIT 1", (record_id,)).fetchone() if wi.table(db, "planned_fueling_versions") else None
    return json.loads(row[0]) if row else None


def exact_report(db, identity, at):
    row = db.execute("SELECT v.* FROM context_versions v JOIN context_records r ON r.id=v.record_id WHERE v.id=? AND r.kind='fueling' AND v.known_at<=?", (identity, at)).fetchone() if wi.table(db, "context_versions") else None
    if row is None:
        raise ValueError("The exact completed-run fueling report is unavailable.")
    report = context_data.decorate(db, row, at)
    if not report["eligible_at_cutoff"] or wi.stamp(report["reported_at"]) > wi.stamp(at):
        raise ValueError("A future-dated fueling report cannot establish completion.")
    return report


def save(store, week, session_id, raw):
    availability.week_bounds(week)
    event = Submission.model_validate(raw)
    submitted = event.model_dump(mode="json")
    request_hash = digest({"week": week, "session_id": session_id, "submitted": submitted})
    with store.connect(create=True, write=True) as db:
        db.execute(SCHEMA)
        prior = db.execute("SELECT request_hash,payload FROM planned_fueling_versions WHERE request_id=?", (event.request_id,)).fetchone()
        if prior:
            if prior[0] != request_hash:
                raise planner.Conflict("This request ID already records different planned fueling notes.")
            return {"record": json.loads(prior[1]), "replayed": True}
        target = anchor(db, week, session_id, event.plan_revision)
        record_id = digest({"week": week, "session_id": session_id, "session_version": target["session_version"]})
        previous = current(db, record_id)
        if event.expected_revision != (previous["version_id"] if previous else None):
            raise planner.Conflict("These planned fueling notes changed. Reload this exact prescription's current notes.")
        at = availability.now()
        if event.tolerance_reported_at and wi.stamp(event.tolerance_reported_at) > wi.stamp(at):
            raise ValueError("Tolerance cannot be reported in the future.")
        completion = None
        if event.completed_report_version:
            report = exact_report(db, event.completed_report_version, at)
            snapshot = planner_snapshot.accepted(db, event.actual_snapshot_id, at)
            account = planner_snapshot.week_accounting(snapshot, week)
            actual = next((a for a in account["actuals"] if a["activity_id"] == event.actual_activity_id), None)
            source = report["target_at_entry"]
            if (not actual or report["activity_id"] != event.actual_activity_id or source["activity_id"] != event.actual_activity_id
                    or source["canonical_version_id"] != actual["canonical_version_id"]):
                raise ValueError("Use the exact completed activity/source from this prescription's week. A current alias is not historical linkage proof.")
            if target["kind"] == "MARATHON_EVENT" and actual["local_date"] != target["prescription"]["local_date"]:
                raise ValueError("A marathon practice completion must link the actual on the race date.")
            if event.practice_status == "COMPLETED" and report["practice_status"] != "COMPLETED":
                raise ValueError("The selected completed-run report does not establish completed practice.")
            completion = {"snapshot_id": event.actual_snapshot_id, "activity": actual, "evidence_known_at_link": at,
                          "report": report, "linked_at": at, "link_actor": event.actor, "link_reason": event.reason}
        record = {"schema_version": VERSION, "record_id": record_id, "week": week, "revision": previous["revision"] + 1 if previous else 1,
                  "previous_id": previous["version_id"] if previous else None, "created_at": at, "submitted": submitted,
                  "anchor": target, "practice_status": event.practice_status, "user_strategy": event.user_strategy,
                  "tolerance": event.tolerance, "tolerance_reported_at": event.tolerance_reported_at,
                  "tolerance_status": "REPORTED" if event.tolerance is not None else "UNKNOWN", "notes": event.notes,
                  "completion": completion, "research_status": "RESEARCH_PENDING", "optional": True,
                  "authority": "No generated dose, readiness score, completed running metres or workout adherence decision."}
        record["version_id"] = digest(record)
        db.execute("INSERT INTO planned_fueling_versions VALUES (?,?,?,?,?,?,?,?)", (record["version_id"], record_id, week, record["revision"], at,
                   event.request_id, request_hash, encoded(record)))
    return {"record": record, "replayed": False}


def projected(db, record, at):
    completion = record["completion"]
    if not completion:
        return {"practice_status": record["practice_status"], "completed_report": None, "state": "NO_ACTUAL_LINK"}
    report = completion["report"]
    row = db.execute("SELECT id FROM context_versions WHERE record_id=? AND known_at<=? ORDER BY revision DESC LIMIT 1", (report["record_id"], at)).fetchone()
    try:
        latest = exact_report(db, row[0], at) if row else None
    except ValueError:
        return {"practice_status": "UNKNOWN", "completed_report": None, "state": "CURRENT_REPORT_WITHHELD",
                "original_linked_report_version": report["version_id"], "reason": "The latest correction is not eligible at this cutoff; it does not establish completed practice."}
    related = []
    # Preserve distinct report families even when one was explicitly linked.
    # Only the original activity/canonical pair is an identity proof; aliases
    # learned later do not make another report historical evidence for this run.
    rows = db.execute("""SELECT v.* FROM context_versions v JOIN context_records r ON r.id=v.record_id
        JOIN (SELECT record_id,max(revision) revision FROM context_versions WHERE known_at<=? GROUP BY record_id) h
        ON h.record_id=v.record_id AND h.revision=v.revision WHERE r.kind='fueling' ORDER BY v.id""", (at,))
    for row in rows:
        value = json.loads(row["payload"])
        source = value["target_at_entry"]
        if source["activity_id"] == completion["activity"]["activity_id"] and source["canonical_version_id"] == completion["activity"]["canonical_version_id"]:
            try:
                related.append(exact_report(db, row["id"], at))
            except ValueError:
                pass  # Future-reported entries are not current completion evidence.
    multiple = len(related) > 1
    return {"practice_status": latest["practice_status"] if latest and not multiple else "UNKNOWN", "completed_report": latest,
            "state": "MULTIPLE_REPORTS" if multiple else "CURRENT_EXACT_REPORT_FAMILY" if latest else "UNKNOWN",
            "reports": related, "uncertainty": "Distinct reports are retained; the link does not resolve their disagreement." if multiple else None,
            "original_linked_report_version": report["version_id"], "identity_basis": "The original exact report family; no current alias grouping or silent selection among unrelated reports."}


def read(store, week, identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            row = db.execute("SELECT payload FROM planned_fueling_versions WHERE week=? AND id=?", (week, identity)).fetchone() if wi.table(db, "planned_fueling_versions") else None
            return json.loads(row[0]) if row else None
        plan = planner.current(db, week)
        offers = []
        if plan:
            for s in plan["sessions"]:
                try:
                    offers.append(anchor(db, week, s["session_id"], plan["version_id"]))
                except ValueError:
                    pass
        race = taper.policy(db)
        if race and week == race["weeks"][-1]:
            offers.append(anchor(db, week, race["race_event"]["session_id"], race["version_id"]))
        for offer in offers:
            key = digest({k: offer[k] for k in ("week", "session_id", "session_version")})
            offer.update(record_id=key, current=current(db, key), practice_status="OFFERED", optional=True, research_status="RESEARCH_PENDING")
        records = [json.loads(r[0]) for r in db.execute("SELECT payload FROM planned_fueling_versions WHERE week=? ORDER BY rowid DESC", (week,))] if wi.table(db, "planned_fueling_versions") else []
        heads = {r["record_id"]: r for r in reversed(records)}
        return {"week": week, "offers": offers, "records": records,
                "current_practice": [{"record_id": k, "version_id": r["version_id"], **projected(db, r, availability.now())} for k, r in heads.items()],
                "missingness": "Optional absent practice and tolerance remain unknown and do not change readiness."}

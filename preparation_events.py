"""P6 sources and due-date receipts inside the shared planner refresh transaction."""
import json
from zoneinfo import ZoneInfo

import availability
from availability import digest, encoded
import goal_forecast
import planner
import runner_settings
import taper
import workload_inputs as wi


def has_work(db, at):
    goal = runner_settings.read_record(db, "goal", as_of=at)
    today = wi.stamp(at).astimezone(ZoneInfo(goal["timezone"])).date().isoformat()
    return bool(taper.policy(db) or today >= goal["review_date"])


def discover(db, at):
    """Unique source keys preserve first discovery, including late/restarted apps."""
    candidates = []
    for table in ("taper_policies", "planned_fueling_versions"):
        if wi.table(db, table):
            for row in db.execute(f"SELECT s.* FROM {table} s LEFT JOIN planner_input_sources p ON p.source=? AND p.source_key=s.id WHERE p.id IS NULL ORDER BY s.rowid", (table,)):
                candidates.append((table, row["id"], row["created_at"], json.loads(row["payload"])))
    goal = runner_settings.read_record(db, "goal", as_of=at)
    today = wi.stamp(at).astimezone(ZoneInfo(goal["timezone"])).date().isoformat()
    if today >= goal["review_date"]:
        value = {"kind": "GOAL_REVIEW_DUE", "scheduled_date": goal["review_date"], "timezone": goal["timezone"], "goal_version": goal["version_id"]}
        candidates.append(("preparation_due", digest(value), at, value))
    selected = taper.policy(db)
    if selected:
        for week in selected["weeks"]:
            if today >= week:
                value = {"kind": "TAPER_WEEK_DUE", "scheduled_date": week, "week": week,
                         "timezone": "Europe/London", "policy_version": selected["version_id"], "goal_version": goal["version_id"]}
                candidates.append(("preparation_due", digest(value), at, value))
    for source, key, known, value in candidates:
        db.execute("INSERT OR IGNORE INTO planner_input_sources VALUES (?,?,?,?,?,?,NULL)",
                   (digest({"source": source, "source_key": key}), source, key, at, known, encoded(value)))


def process(db, store, sources, snapshot_id, at):
    selected, previous = taper.policy(db), taper.current(db)
    p6 = [s for s in sources if s["source"] in ("preparation_due", "taper_policies", "planned_fueling_versions")]
    # Once explicitly prepared, later material evidence can create a new review,
    # never an approval. Due-only delivery must run even if #56 compares NO_OP.
    inputs = [s for s in sources if s["source"] not in ("planned_fueling_versions",)] if previous else []
    relevant = {s["id"]: s for s in p6 + inputs}
    if not relevant:
        return []
    taper.initialize(db)
    relevant = [s for s in relevant.values() if not db.execute("SELECT 1 FROM preparation_receipts WHERE source_id=?", (s["id"],)).fetchone()]
    if not relevant:
        return []
    due = [s for s in relevant if s["source"] == "preparation_due" and json.loads(s["payload"])["kind"] == "TAPER_WEEK_DUE"]
    result = None
    if selected and snapshot_id and (due or previous and inputs):
        goal = runner_settings.read_record(db, "goal", as_of=at)
        raw = {"request_id": "taper-inputs-" + digest([s["id"] for s in relevant]),
               "expected_revision": previous["version_id"] if previous else None,
               "expected_plans": {w: (planner.current(db, w) or {}).get("version_id") for w in taper.taper_weeks(goal, selected["config"]["reductions"])},
               "policy_version": selected["version_id"], "snapshot_id": snapshot_id,
               "actor": "Automatic input reconciliation", "reason": "Due taper or newly recorded inputs; prepare a review without target or goal consent."}
        result = taper.prepare_in_db(db, raw, at=at, ingress_active=bool(store.active_provider_attempts), automatic=True)
    receipts = []
    for source in relevant:
        value = json.loads(source["payload"])
        review = None
        if source["source"] == "preparation_due" and value["kind"] == "GOAL_REVIEW_DUE":
            review = goal_forecast.in_db(db, snapshot_id=snapshot_id, goal_version=value["goal_version"], at=at)
        payload = {"version": "preparation-input-receipt-v1", "source_id": source["id"], "source": source["source"],
                   "scheduled_date": value.get("scheduled_date"), "discovered_at": source["discovered_at"], "processed_at": at,
                   "status": "OPTIONAL_GOAL_REVIEW_RECORDED" if review else "TAPER_REVIEW_RECORDED" if result and not result["replayed"] else "TAPER_INPUTS_UNCHANGED" if result else "INPUT_RECORDED",
                   "taper_version": result["record"]["version_id"] if result else None,
                   "goal_review": review, "authority": "NO_TARGET_APPROVAL_OR_GOAL_CHANGE"}
        db.execute("INSERT INTO preparation_receipts VALUES (?,?,?)", (source["id"], at, encoded(payload)))
        receipts.append(payload)
    return receipts


def receipts(db):
    return [json.loads(r[0]) for r in db.execute("SELECT payload FROM preparation_receipts ORDER BY rowid DESC LIMIT 100")] if wi.table(db, "preparation_receipts") else []


def receipt(db, identity):
    row = db.execute("SELECT payload FROM preparation_receipts WHERE source_id=?", (identity,)).fetchone() if wi.table(db, "preparation_receipts") else None
    return json.loads(row[0]) if row else None

"""Read only the frozen G6 contract; no effort, estimator or physiology calculation."""
from datetime import timedelta
from zoneinfo import ZoneInfo

import availability
import fitness
import fm_snapshots
from planner_numbers import rounded_distance
import workload
import workload_processing
import workload_inputs as wi

VERSION = "planner-g6-start-week-v1"


def accepted(db, identity, decided_at):
    row = fm_snapshots.get_row(db, identity)
    try:
        t, k, c, d = [wi.stamp(v) for v in (row["event_cutoff"], row["knowledge_cutoff"], row["created_at"], decided_at)]
        if max(t, k, c) > d:
            raise ValueError("FUTURE: snapshot event, knowledge and creation times must precede the decision.")
        if not t <= k <= c or row["kind"] not in (fm_snapshots.AS_KNOWN, fm_snapshots.RECONSTRUCTION):
            raise ValueError("INVALID: snapshot clocks or reconstruction kind.")
        if row["kind"] == fm_snapshots.AS_KNOWN and t != k:
            raise ValueError("INVALID: an as-known snapshot requires K = T.")
        bundle, result = fitness.unpack(row["inputs"]), fitness.unpack(row["result"])
        if (bundle["version"] != fm_snapshots.VERSION or wi.digest(bundle) != row["input_hash"]
                or wi.digest({"version": bundle["version"], "input_hash": row["input_hash"]}) != identity
                or bundle["g5"]["event_cutoff"] != row["event_cutoff"]
                or bundle["g5"]["knowledge_cutoff"] != row["knowledge_cutoff"]
                or bundle["configuration"]["fitness"]["version"] != row["config_version"]
                or result["lineage"]["fitness_config"] != row["config_version"]
                or result["fitness"]["event_cutoff"] != row["event_cutoff"]
                or result["fitness"]["knowledge_cutoff"] != row["knowledge_cutoff"]
                or result["fitness"]["config_version"] != row["config_version"]
                or not result["fitness"]["algorithm_version"]
                or result["lineage"]["code"] != {"g6": bundle["code_sha256"], "g5": bundle["g5"]["code_sha256"], **bundle["g5"]["upstream"]}
                or result["planner"]["basis"] != "START" or result["planner"]["timezone"] != "Europe/London"):
            raise ValueError("INVALID: snapshot input, configuration or algorithm lineage does not match.")
        source_rows = {r["activity_id"]: r for r in bundle["g5"]["workload"]["activities"]}
        seen = set()
        for actual in result["planner"]["actuals"]:
            source = source_rows[actual["activity_id"]]
            tokens = set(actual["workout_tokens"])
            if (not tokens or seen.intersection(tokens) or not actual["completed_by_cutoff"]
                    or wi.stamp(actual["end_utc"]) > t or wi.stamp(actual["start_utc"]) > wi.stamp(actual["end_utc"])
                    or wi.stamp(actual["canonical_created_at"]) > k
                    or actual["source_created_at"] is not None and wi.stamp(actual["source_created_at"]) > k
                    or actual["canonical_version_id"] != source["canonical_version_id"]
                    or actual["source_version_id"] != source["selected_source_version_id"]
                    or actual["distance_m"] != source["measures"]["distance_m"]
                    or actual["start_utc"] != source["timing"]["start_utc"] or actual["end_utc"] != source["timing"]["end_utc"]):
                raise ValueError("INVALID: accepted actuals violate source lineage, completion or deduplication.")
            seen.update(tokens)
        newer = db.execute("SELECT id FROM fm_snapshots WHERE knowledge_cutoff>? AND created_at<=? ORDER BY knowledge_cutoff DESC LIMIT 1",
                           (row["knowledge_cutoff"], wi.utc(decided_at))).fetchone()
        return {"header": fm_snapshots.header(row), "adapter_version": VERSION, "lineage": result["lineage"],
                "configuration": bundle["configuration"], "validation": result["validation"],
                "quality": result["fitness"]["quality"], "recovery": result["fitness"]["recovery"],
                "planner": result["planner"], "freshness": {
                    "state": "STALE" if newer else "AGE_UNASSESSED", "newer_snapshot_id": newer[0] if newer else None,
                    "age_seconds": str((d - t).total_seconds()), "maximum_age_seconds": None,
                    "policy": "No validated maximum age is defined; age and newer saved evidence are shown."}}
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError("INVALID: the G6 snapshot contract is incomplete.") from exc


def week_accounting(snapshot, week):
    first, last, start, end = availability.week_bounds(week)
    cutoff = wi.stamp(snapshot["header"]["event_cutoff"])
    source = snapshot["planner"]
    window = next((w for w in source["weeks"] if w["local_from"] == week), None)
    report = window["planner_start"] if window else None
    future = cutoff < start
    rows = []
    for actual in source["actuals"]:
        begin = wi.stamp(actual["start_utc"])
        if not start <= begin < end:
            continue
        finish = wi.stamp(actual["end_utc"])
        local = begin.astimezone(ZoneInfo(availability.ZONE))
        end_local = finish.astimezone(ZoneInfo(availability.ZONE))
        end_week = end_local.date() - timedelta(days=end_local.weekday())
        conversion = rounded_distance(actual["distance_m"]) if actual["distance_m"] is not None else {
            "source_distance_m": None, "distance_m": None, "conversion_delta_m": None, "conversion_version": "planner-distance-half-up-v1", "quantum_m": 1}
        rows.append({**actual, **conversion, "local_start": local.isoformat(), "local_start_fold": local.fold,
                     "local_date": local.date().isoformat(), "planner_start_week": week,
                     "fm_end_week": end_week.isoformat(), "cross_week": end_week != first,
                     "source_url": f"/api/snapshots/{snapshot['header']['id']}/activities/{actual['activity_id']}"})
    rows.sort(key=lambda r: (r["start_utc"], r["activity_id"]))
    if report is None and not future:
        # G3 limits its display to 17 weeks, not its frozen input history.
        # Reuse its interval policy on G6's saved evidence for older P1 weeks.
        span = (start, min(end, cutoff), True, end > cutoff)
        census = workload.coverage({"records": source["coverage"], "event_cutoff": snapshot["header"]["event_cutoff"]}, span, "START")
        gaps = [g for g in source["processing_gaps"] if workload_processing.affects(g, span, "START", cutoff)]
        unassigned = sum(workload_processing.affects({"timing": None,
            "known_start_utc": r["accepted_summary"].get("start_utc") if r["timing_issue"] != "INVALID_TIMING" else None},
            span, "START", cutoff) for r in source["unassigned"])
        report = workload.summarize(rows, census, unassigned, gaps)
    if report and set(report["activity_ids"]) != {r["activity_id"] for r in rows}:
        raise ValueError("INVALID: G6 START membership disagrees with its accepted actual rows.")
    subtotal = sum(r["distance_m"] for r in rows if r["distance_m"] is not None)
    complete = bool(report and report["measures"]["distance_m"]["status"] == "COMPLETE")
    return {"week": week, "timezone": availability.ZONE, "basis": "CANONICAL_START",
            "fm_basis": "CANONICAL_END", "start_utc": wi.utc(start.isoformat()), "end_exclusive_utc": wi.utc(end.isoformat()),
            "local_start": start.astimezone(ZoneInfo(availability.ZONE)).isoformat(),
            "local_end_exclusive": end.astimezone(ZoneInfo(availability.ZONE)).isoformat(),
            "observed_through": min(cutoff, end).isoformat() if not future else None,
            "week_state": "FUTURE" if future else "CLOSED" if end <= cutoff else "OPEN",
            "known_completed_m": subtotal, "completed_m": 0 if future else subtotal if complete else None,
            "completeness": "COMPLETE_TO_CUTOFF" if complete else "NOT_STARTED" if future else "PARTIAL" if rows else "UNKNOWN",
            "closed_week_complete": complete and end <= cutoff, "actuals": rows,
            "coverage": report["coverage"] if report else None,
            "processing": report["processing"] if report else None,
            "unassigned_timing_count": report["unassigned_timing_count"] if report else None,
            "missing_distance_count": sum(r["distance_m"] is None for r in rows),
            "unassigned": source["unassigned"], "excluded": source["excluded"], "processing_gaps": source["processing_gaps"],
            "outside_fm_display_window": window is None and not future,
            "future_dates_are_history_gaps": False}

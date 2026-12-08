"""Read-only descriptive measures from immutable coaching and outcome evidence."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, localcontext
import json
from fractions import Fraction
from zoneinfo import ZoneInfo

import audit_provenance
import availability
import fitness
import fitness_recovery
import fm_snapshots
import forecast_validation
import workload_inputs as wi

VERSION = "coaching-outcomes-v1"
ZONE = ZoneInfo("Europe/London")


def parameters(from_week=None, to_week=None, as_of=None):
    cutoff = wi.utc(as_of or availability.now())
    if wi.stamp(cutoff) > wi.stamp(availability.now()):
        raise ValueError("The knowledge cutoff cannot be in the future.")
    today = wi.stamp(cutoff).astimezone(ZONE).date()
    last = date.fromisoformat(to_week) if to_week else today - timedelta(days=today.weekday())
    first = date.fromisoformat(from_week) if from_week else last - timedelta(weeks=11)
    availability.week_bounds(first.isoformat())
    availability.week_bounds(last.isoformat())
    if first > last or (last - first).days > 103 * 7:
        raise ValueError("Choose an inclusive range of 1–104 Monday weeks.")
    return first, last, cutoff


def rate(numerator, denominator, basis, *, unknown=0, eligible=None):
    with localcontext() as ctx:
        ctx.prec = 28
        percent = str((Decimal(numerator) * 100 / denominator).quantize(Decimal(".01"))) if denominator else None
    return {"numerator": numerator, "denominator": denominator, "percent": percent,
            "denominator_basis": basis, "unknown": unknown,
            **({"eligible_observations": eligible} if eligible is not None else {}),
            "status": "OBSERVED" if denominator else "ZERO_DENOMINATOR" if eligible else "NO_ELIGIBLE_OBSERVATIONS"}


def payload(row):
    return fitness.unpack(row["payload"]) if isinstance(row["payload"], bytes) else json.loads(row["payload"])


def records(db, table, cutoff):
    if db is None or not wi.table(db, table):
        return []
    values = []
    for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
        value = payload(row)
        clock = value.get("created_at") or value.get("received_at") or value.get("processed_at")
        if clock and wi.stamp(clock) <= wi.stamp(cutoff):
            values.append(value)
    return values


def week_of(stamp):
    day = wi.stamp(stamp).astimezone(ZONE).date()
    return (day - timedelta(days=day.weekday())).isoformat()


def audit_link(week, revision):
    return f"/audit?week={week}&version={revision}"


def prescription_key(plan):
    fields = ("category", "purpose", "distance_m", "upper_duration_s", "segments", "intensity_method", "tags", "priority")
    return sorted(wi.encoded({**{k: s.get(k) for k in fields},
        "roles": sorted(r for r in s.get('source_refs', []) if r.startswith('role:')),
        "start": (s.get("start") or {}).get("utc"), "end": (s.get("end") or {}).get("utc")}) for s in plan["sessions"])


def chronology(closeout):
    if not closeout:
        return "NOT_RECORDED"
    detailed = closeout.get("evaluation", {}).get("chronology")
    if not detailed:
        return "LEGACY_TIMING_NOT_ESTABLISHED"
    states = [detailed["effective_target"]["status"], *(r["status"] for r in detailed["sessions"])]
    return "PROSPECTIVE" if all(s == "PROSPECTIVE" for s in states) else "MIXED" if "PROSPECTIVE" in states else "RETROSPECTIVE_OR_UNESTABLISHED"


def role(session):
    roles = [r[5:] for r in session.get("source_refs", []) if r.startswith("role:")]
    if len(set(roles)) == 1 and roles[0] in ("LONG_RUN", "PRIMARY_QUALITY", "SECOND_QUALITY", "EASY"):
        return roles[0]
    return "LONG_RUN" if session.get("category") == "LONG_RUN" else "UNKNOWN"


def timing(session):
    return (session.get("start") or {}).get("utc")


class Identities:
    """Union only saved identity evidence visible in this report, never live aliases."""
    def __init__(self):
        self.parents = {}

    def root(self, token):
        self.parents.setdefault(token, token)
        if self.parents[token] != token:
            self.parents[token] = self.root(self.parents[token])
        return self.parents[token]

    def add(self, tokens):
        tokens = sorted(set(tokens))
        if not tokens:
            return None
        roots = [self.root(t) for t in tokens]
        owner = min(roots)
        for key in roots:
            self.parents[key] = owner
        return owner


def week_summary(week, history, closeouts, cutoff):
    current = history[-1] if history else None
    closed = closeouts.get((current or {}).get("closeout_id"))
    changes = []
    prior_target, prior_sessions = None, None
    for plan in history:
        if plan["status"] == "COMPLETED" or plan["active_approved_m"] is None:
            continue
        target, sessions = plan["active_approved_m"], prescription_key(plan)
        distance_change = prior_target is not None and target != prior_target
        session_change = prior_sessions is not None and sessions != prior_sessions
        if distance_change or session_change:
            changes.append({"event_id": plan["event_id"], "plan_revision": plan["version_id"],
                "recorded_at": plan["created_at"], "target_changed": distance_change,
                "session_prescription_changed": session_change, "cause": plan["cause_code"],
                "lifecycle_status": plan["status"], "activation_status": plan["activation_status"],
                "decision": plan["decision"],
                "source_url": audit_link(week, plan["version_id"])})
        prior_target = target
        if sessions or prior_sessions is not None:
            prior_sessions = sessions
    _, _, _, end = availability.week_bounds(week)
    account = (closed or current or {}).get("accounting", {})
    sessions = closed["sessions"] if closed else []
    return {"week": week, "period_ended": end <= wi.stamp(cutoff),
        "status": current["status"] if current else "NO_PLAN", "plan_revision": current["version_id"] if current else None,
        "closeout_id": closed["version_id"] if closed else None, "closeout_revision": closed["revision"] if closed else None,
        "source_url": audit_link(week, current["version_id"]) if current else f"/planner?week={week}",
        "chronology": chronology(closed), "original_approved_m": (current or {}).get("original_approved_m"),
        "approved_m": (current or {}).get("active_approved_m"), "completed_m": account.get("completed_m"),
        "known_completed_m": account.get("known_completed_m"), "coverage": account.get("completeness", "NOT_RECORDED"),
        "changes": changes, "sessions": sessions, "actuals": account.get("actuals", []),
        "closeout_submission": (closed or {}).get("submitted"),
        "closeout_prescription_revision": (closed or {}).get("prescription_revision"),
        "race_actuals": account.get("race_actuals", []), "exclusions": [],
        "distance_fraction": (closed or {}).get("adherence", {}).get("distance_fraction")}


def mechanical(history, schedules, recoveries, tapers, weeks):
    plans = {p["version_id"]: p for values in history.values() for p in values}
    session_versions = {s["version_id"]: s for p in plans.values() for s in p["sessions"]}
    def session_root(session):
        seen = set()
        while session.get("previous_version_id") in session_versions and session["version_id"] not in seen:
            seen.add(session["version_id"])
            session = session_versions[session["previous_version_id"]]
        return session["version_id"]
    candidates, acknowledgements, flagged, assessed, unassessed = {}, {}, {}, set(), set()
    for week, values in history.items():
        for plan in values:
            for ack in plan.get("acknowledgements", []):
                acknowledgements[ack["acknowledgement_id"]] = {"week": week, "kind": "P0_WARNING_ACKNOWLEDGEMENT", **ack,
                    "source_url": audit_link(week, plan["version_id"])}
    for family, values in (("scheduling", schedules), ("recovery", recoveries), ("taper", tapers)):
        for value in values:
            decision = value.get("decision") or {}
            target = plans.get(decision.get("target_approval_revision"))
            week = value.get("week") or (target or {}).get("week")
            if week not in weeks:
                continue
            if decision.get("warning_ids"):
                key = family + ":" + decision["request_id"]
                acknowledgements[key] = {"week": week, "kind": "SPECIFIC_WARNING_ACKNOWLEDGEMENT", "decision": decision,
                    "version_id": value["version_id"], "source_url": f"/api/{family}/versions/{value['version_id']}" if family == "taper"
                    else f"/api/{family}/weeks/{week}/versions/{value['version_id']}"}
    for value in schedules:
        week, result = value["week"], value["result"]
        if week not in weeks:
            continue
        key = (week, result["candidate_id"])
        if key in candidates:
            continue
        target, actual, future = (result.get(k) for k in ("target_m", "completed_m", "future_m"))
        eligible = result["status"] == "FEASIBLE" and target is not None and actual is not None and future is not None
        candidates[key] = {"week": week, "candidate_id": key[1], "version_id": value["version_id"],
            "recorded_at": value["created_at"], "status": result["status"],
            "distance_equality_checked": eligible, "distance_equality_holds": future == max(0, target - actual) if eligible else None,
            "target_m": target, "completed_m": actual, "allocated_m": future,
            "source_url": f"/api/scheduling/weeks/{week}/versions/{value['version_id']}"}
        plan = plans.get(value["planner_revision_id"])
        lookup = {s["session_id"]: s for s in (plan or {}).get("sessions", [])}
        warning_ids = {w["source"] for w in result.get("warnings", []) if w["code"] == "SESSION_DISTANCE_REVIEW"}
        for session in result["sessions"]:
            frozen = lookup.get(session["session_id"])
            root = session_root(frozen) if frozen else value["version_id"] + ":" + session["session_id"]
            identity = (week, root)
            if session.get("exposure", {}).get("status") == "CALCULABLE" and frozen:
                assessed.add(identity)
            else:
                unassessed.add(identity)
            if session["session_id"] in warning_ids:
                flagged[identity] = {"week": week, "session_lineage": root, "session_id": session["session_id"],
                    "source_url": candidates[key]["source_url"]}
    return list(candidates.values()), list(acknowledgements.values()), list(flagged.values()), assessed, unassessed - assessed


def rearrangements(history):
    """Follow actual P0 revision ancestry, without matching reused local IDs."""
    versions = {s['version_id']: s for plans in history.values() for p in plans for s in p['sessions']}
    assessed, unknown, moved, changes = set(), set(), set(), []
    seen = set()
    for week, plans in history.items():
        for plan in plans:
            if plan['status'] == 'COMPLETED' or plan['active_approved_m'] is None:
                continue
            for session in plan['sessions']:
                if session['version_id'] in seen:
                    continue
                seen.add(session['version_id'])
                parent = versions.get(session.get('previous_version_id'))
                intervening = []
                while parent and not timing(parent) and parent['version_id'] not in intervening:
                    intervening.append(parent['version_id'])
                    parent = versions.get(parent.get('previous_version_id'))
                anchor, chain = session, set()
                while anchor.get('previous_version_id') in versions and anchor['version_id'] not in chain:
                    chain.add(anchor['version_id'])
                    anchor = versions[anchor['previous_version_id']]
                identity = (week, anchor['version_id'])
                if timing(session) and not anchor.get('previous_version_id'):
                    assessed.add(identity)
                else:
                    unknown.add(identity)
                if parent and timing(parent) and timing(session):
                    before = wi.stamp(timing(parent)).astimezone(ZONE).date().isoformat()
                    after = wi.stamp(timing(session)).astimezone(ZONE).date().isoformat()
                    if before != after:
                        moved.add(identity)
                        changes.append({'week': week, 'session_lineage': identity[1], 'from_date': before, 'to_date': after,
                            'previous_session_version': parent['version_id'], 'session_version': session['version_id'],
                            'intervening_unplaced_versions': intervening,
                            'recorded_at': plan['created_at'], 'activation_status': plan['activation_status'],
                            'source_url': audit_link(week, plan['version_id'])})
    return {'rate': rate(len(moved & assessed), len(assessed),
        'Stored session lineages with a dated prescription and complete ancestry; counts date changes once per lineage, including proposals. Activation state is retained in each source.',
        unknown=len(unknown - assessed)), 'changes': changes}


REPORTED_OUTCOMES = ('COMPLETED', 'SHORTENED', 'MISSED')


def reconcile_sessions(week, history, identities, overlapping_workouts):
    """One observation per prescribed lineage, retaining every reported version."""
    versions = {s['version_id']: s for plan in history for s in plan['sessions']}
    versions.update({s['prescription']['version_id']: s['prescription'] for s in week['sessions']})
    submission = week['closeout_submission']
    explicit = {(e.get('plan_revision') or submission.get('plan_revision') or week['closeout_prescription_revision'], e['session_id'])
        for e in submission['entries']} if submission and isinstance(submission.get('entries'), list) else None
    groups = defaultdict(list)
    for entry in week['sessions']:
        origin = ('EXPLICIT_ENTRY' if (entry['plan_revision'], entry['session_id']) in explicit else 'GENERATED_UNREPORTED') if explicit is not None else 'NOT_RECORDED'
        entry = {**entry, 'submission_evidence': origin}
        prescription, chain = entry['prescription'], []
        complete = True
        while prescription:
            if prescription['version_id'] in chain:
                complete = False
                break
            chain.append(prescription['version_id'])
            previous = prescription.get('previous_version_id')
            if not previous:
                break
            prescription = versions.get(previous)
            if prescription is None:
                complete = False
        groups[chain[-1]].append((entry, chain, complete))
    observations = []
    for root, evidence in sorted(groups.items()):
        # A newer default placeholder is not a runner correction. Prefer actual
        # submitted entries; older stores without submissions retain their saved
        # reported outcomes, without claiming that submission provenance exists.
        choices = [item for item in evidence if item[0]['submission_evidence'] == 'EXPLICIT_ENTRY']
        if not choices and explicit is None:
            choices = [item for item in evidence if item[0]['outcome'] in REPORTED_OUTCOMES]
        choices = choices or evidence
        leaves = [entry for entry, _, _ in choices if not any(
            entry['session_version'] in chain[1:] for _, chain, _ in choices)]
        selected = max(choices, key=lambda item: (len(item[1]), item[0]['session_version']))[0]
        latest = max(evidence, key=lambda item: (len(item[1]), item[0]['session_version']))[0]
        reasons = []
        if not all(complete for _, _, complete in evidence):
            reasons.append('SESSION_ANCESTRY_INCOMPLETE')
        if len({entry['session_version'] for entry in leaves}) != 1:
            reasons.append('AMBIGUOUS_SESSION_ANCESTRY')
        if len({wi.encoded(entry) for entry in leaves}) > 1:
            reasons.append('CONFLICTING_SESSION_REPORTS')
        actuals = {identities.root(entry['actual']['workout_tokens'][0]) for entry, _, _ in evidence if entry['actual']}
        if len(actuals) > 1:
            reasons.append('MULTIPLE_WORKOUTS_FOR_ONE_SESSION_LINEAGE')
        if actuals and not selected['actual']:
            reasons.append('EARLIER_COMPLETION_CONFLICTS_WITH_LATEST_OUTCOME')
        if actuals & overlapping_workouts:
            reasons.append('WORKOUT_IDENTITY_OVERLAP')
        observations.append({**selected, 'session_lineage': root,
            'outcome': 'UNKNOWN' if reasons else selected['outcome'],
            'resolution': 'CONFLICT' if reasons else 'LATEST_EXPLICIT_DESCENDANT' if selected['submission_evidence'] == 'EXPLICIT_ENTRY' else 'SAVED_OUTCOME',
            'exclusions': reasons, 'latest_prescription_version': latest['session_version'],
            'explicit_versions': [entry['session_version'] for entry, _, _ in evidence if entry['submission_evidence'] == 'EXPLICIT_ENTRY'],
            'reported_versions': [entry['session_version'] for entry, _, _ in evidence],
            'reported_plan_revisions': [entry['plan_revision'] for entry, _, _ in evidence],
            'selected_reported_outcome': selected['outcome'], 'workout_identities': sorted(actuals)})
    links = defaultdict(list)
    for index, observation in enumerate(observations):
        for identity in observation['workout_identities']:
            links[identity].append(index)
    for indexes in links.values():
        if len(indexes) > 1:
            for index in indexes:
                observation = observations[index]
                observation['outcome'], observation['resolution'] = 'UNKNOWN', 'CONFLICT'
                observation['exclusions'].append('ONE_WORKOUT_LINKED_TO_MULTIPLE_SESSION_LINEAGES')
    return observations


def outcome_strata(weeks):
    result = []
    for kind in sorted({w['chronology'] for w in weeks}):
        group = [w for w in weeks if w['chronology'] == kind]
        paired = [w for w in group if not w['exclusions'] and w['approved_m'] is not None]
        sessions = [s for w in group if w['closeout_id'] for s in w['session_observations']]
        reported = [s for s in sessions if s['outcome'] in REPORTED_OUTCOMES]
        result.append({'chronology': kind, 'weeks': len(group), 'closed_weeks': sum(bool(w['closeout_id']) for w in group),
            'distance_adherence': rate(sum(w['completed_m'] for w in paired), sum(w['approved_m'] for w in paired),
                'Approved metres in closed, authoritative, non-overlapping weeks in this chronology only.', unknown=len(group) - len(paired), eligible=len(paired)),
            'session_outcomes': {key: sum(s['outcome'] == key for s in sessions) for key in ('COMPLETED', 'SHORTENED', 'MISSED', 'UNREPORTED')},
            'ambiguous_session_outcomes': sum(s['outcome'] == 'UNKNOWN' for s in sessions),
            'explicitly_missed': rate(sum(s['outcome'] == 'MISSED' for s in reported), len(reported),
                'Reported closed session outcomes in this chronology only.', unknown=len(sessions) - len(reported))})
    return result


def target_decisions(history):
    decisions, seen = [], set()
    for week, plans in history.items():
        for plan in plans:
            proposal = plan.get('proposal') or {}
            parameters = as_object(proposal.get('policy_parameters'))
            manual = as_object(as_object(parameters.get('option_provenance')).get('manual'))
            for approval in plan.get('approvals', []):
                key = approval['approval_id']
                if key in seen:
                    continue
                seen.add(key)
                matched = proposal.get('candidate_id') == approval['candidate_id']
                source = manual if (matched and manual.get('source') == 'RUNNER_ENTRY'
                    and type(manual.get('target_m')) is int and manual['target_m'] == approval['approved_m']
                    and isinstance(manual.get('reason'), str) and manual['reason'].strip()
                    and isinstance(manual.get('actor'), str) and manual['actor'].strip()) else None
                manual_reason = parameters.get('manual_target_reason') if matched and isinstance(proposal.get('progression'), dict) else None
                if not isinstance(manual_reason, str) or not manual_reason.strip():
                    manual_reason = None
                replacement = matched and proposal.get('cause_code') == 'USER_EDIT' and proposal.get('previous_approved_m') is not None
                if approval['action'] != 'APPROVE_TARGET':
                    kind = 'STANDING_POLICY_APPLICATION'
                elif approval['option_id'] == 'manual' and (source or manual_reason):
                    kind = 'RUNNER_ENTERED_ALTERNATIVE'
                elif replacement and approval['approved_m'] != proposal['previous_approved_m']:
                    kind = 'EXPLICIT_TARGET_REPLACEMENT'
                else:
                    kind = 'TARGET_SELECTION'
                decisions.append({'week': week, 'kind': kind, 'committed': True, 'approval': approval,
                    'options': proposal.get('options') if matched else None,
                    'previous_approved_m': proposal.get('previous_approved_m') if matched else None,
                    'manual_entry': source, 'manual_target_reason': manual_reason,
                    'source_url': audit_link(week, plan['version_id'])})
            rejection = proposal.get('rejection')
            if rejection and rejection['rejection_id'] not in seen:
                seen.add(rejection['rejection_id'])
                decisions.append({'week': week, 'kind': 'TARGET_REJECTED', 'committed': False,
                    'decision': rejection, 'options': proposal['options'], 'source_url': audit_link(week, plan['version_id'])})
    explicit = [r for r in decisions if r['committed'] and r['kind'] != 'STANDING_POLICY_APPLICATION']
    overrides = [r for r in explicit if r['kind'] in ('RUNNER_ENTERED_ALTERNATIVE', 'EXPLICIT_TARGET_REPLACEMENT')]
    return {'decisions': decisions, 'rate': rate(len(overrides), len(explicit),
        'Distinct committed explicit target approvals: documented runner-entered alternatives or USER_EDIT replacements of a prior target. Rejections, standing policy applications and warning acknowledgements are separate; no safety or clinical intent is inferred.')}


def as_object(value):
    """Public P0 provenance is opaque JSON; its nested shape is not a schema."""
    return value if isinstance(value, dict) else {}


def report(store, *, from_week=None, to_week=None, as_of=None):
    first, last, cutoff = parameters(from_week, to_week, as_of)
    week_ids = [(first + timedelta(weeks=i)).isoformat() for i in range((last - first).days // 7 + 1)]
    with store.history() as db:
        history = defaultdict(list)
        for value in records(db, "planner_revisions", cutoff):
            if value["week"] in week_ids:
                history[value["week"]].append(value)
        closeouts = {c["version_id"]: c for c in records(db, "outcome_closeouts", cutoff)}
        weeks = [week_summary(w, history[w], closeouts, cutoff) for w in week_ids]
        schedules = records(db, "scheduling_versions", cutoff)
        candidates, acknowledgements, flagged, assessed, unassessed = mechanical(history, schedules,
            records(db, "recovery_versions", cutoff), records(db, "taper_versions", cutoff), week_ids)
        rearranged = rearrangements(history)
        targets = target_decisions(history)
        transactions, missing_timing = {}, 0
        for plan in (p for values in history.values() for p in values):
            value = audit_provenance.read(db, "planner_revisions", plan["version_id"])
            if value["status"] == "RECORDED":
                transactions[value["transaction_id"]] = value
            else:
                missing_timing += 1
        adaptation = observations(db, weeks, cutoff, first.isoformat(), last.isoformat())
    identities = Identities()
    for group in adaptation["identity_evidence"]:
        identities.add(group["workout_tokens"])
    for week in weeks:
        for actual in week["actuals"]:
            identities.add(actual["workout_tokens"])
    membership = defaultdict(list)
    for week in weeks:
        if week["closeout_id"]:
            for actual in week["actuals"]:
                membership[identities.root(actual["workout_tokens"][0])].append(week["week"])
    overlapping_workouts = {identity for identity, members in membership.items() if len(members) > 1}
    cross_week = set().union(*(set(members) for members in membership.values() if len(set(members)) > 1)) if membership else set()
    within_week = {week for members in membership.values() for week in members if members.count(week) > 1}
    for week in weeks:
        if not week["closeout_id"]:
            week["exclusions"].append("NO_EXPLICIT_CLOSEOUT")
        if week["completed_m"] is None:
            week["exclusions"].append("AUTHORITATIVE_DISTANCE_UNKNOWN")
        if week["week"] in cross_week:
            week["exclusions"].append("WORKOUT_IDENTITY_OVERLAPS_ANOTHER_WEEK")
        if week['week'] in within_week:
            week['exclusions'].append('WORKOUT_IDENTITY_OVERLAPS_WITHIN_WEEK')
        week['session_observations'] = reconcile_sessions(week, history[week['week']], identities, overlapping_workouts)
        week['actual_for_rates_m'] = None if week['exclusions'] else week['completed_m']
    paired = [w for w in weeks if not w["exclusions"] and w["approved_m"] is not None]
    eligible = [w for w in weeks if w["approved_m"] is not None]
    ended = [w for w in eligible if w["period_ended"]]
    closed = [w for w in ended if w["closeout_id"]]
    sessions = [s for w in closed for s in w["session_observations"]]
    reported = [s for s in sessions if s["outcome"] in REPORTED_OUTCOMES]
    declared = [c for c in candidates if c["status"] in ("FEASIBLE", "CONFLICT", "IMPOSSIBLE")]
    equalities = [c for c in candidates if c["distance_equality_checked"]]
    scheduled_links = [s for s in reported if s["actual"] and timing(s["prescription"])]
    moved = [s for s in scheduled_links if wi.stamp(timing(s["prescription"])).astimezone(ZONE).date()
             != wi.stamp(s["actual"]["start_utc"]).astimezone(ZONE).date()]
    durations = [v["elapsed_ns"] for v in transactions.values()]
    ordered_durations = sorted(durations)
    middle = len(durations) // 2
    median_ns = (Decimal(ordered_durations[middle]) if len(durations) % 2 else
                 (Decimal(ordered_durations[middle - 1]) + Decimal(ordered_durations[middle])) / 2) if durations else None
    approved_weeks = {w["week"] for w in eligible}
    metrics = {
        "closed_weeks": rate(len(closed), len(ended), "Approved weeks ended by the cutoff; an unreported week is not missed."),
        "distance_adherence": rate(sum(w["completed_m"] for w in paired), sum(w["approved_m"] for w in paired),
            "Approved metres in explicitly closed weeks with authoritative actual totals and no within-week or cross-week identity overlap.", unknown=len(weeks) - len(paired), eligible=len(paired)),
        "changed_weeks": rate(sum(bool(w["changes"]) for w in eligible), len(eligible), "Weeks with an approved target and a recorded target/session prescription change, including proposed session allocations. Initial publication and closeout corrections are not changes; source activation state is retained."),
        "warning_acknowledgement_weeks": rate(len({a["week"] for a in acknowledgements} & approved_weeks), len(eligible), "Approved weeks; only deliberate recorded warning decisions count, not passive views or ordinary approval."),
        "meaningful_conflicts": rate(sum(c["status"] in ("CONFLICT", "IMPOSSIBLE") for c in declared), len(declared),
            "Distinct assessed scheduling candidates; unscheduled P0 CONFLICT and uncertain feasibility are excluded.", unknown=len(candidates) - len(declared)),
        "distance_equality_violations": rate(sum(not c["distance_equality_holds"] for c in equalities), len(equalities), "FEASIBLE scheduling candidates with known target, actual and allocated metres."),
        "flagged_sessions": rate(sum((s["week"], s["session_lineage"]) in assessed for s in flagged), len(assessed), "Distinct week + stored session ancestry with calculable preceding-session history; repeat approvals and revisions of the same session count once. Flags without established ancestry remain in the evidence list, outside the rate.", unknown=len(unassessed)),
        "explicitly_missed": rate(sum(s["outcome"] == "MISSED" for s in reported), len(reported), "Distinct closed session lineages; latest explicit descendant outcomes count once. Generated placeholders do not replace an explicit report. Unreported or conflicting outcomes are excluded.", unknown=len(sessions) - len(reported)),
        "different_date_completion": rate(len(moved), len(scheduled_links), "Linked completed/shortened sessions with an exact prescribed start; compares London dates, not within-day lateness.", unknown=sum(bool(s["actual"]) and not timing(s["prescription"]) for s in reported)),
        "rearranged_sessions": rearranged['rate'],
        "committed_target_overrides": targets['rate'],
    }
    for selected_role in ("LONG_RUN", "PRIMARY_QUALITY"):
        selected = [s for s in reported if role(s["prescription"]) == selected_role]
        metrics[selected_role.lower() + "_completion"] = rate(sum(s["outcome"] == "COMPLETED" for s in selected), len(selected),
            "Reported outcomes with this explicit recorded role; completion means the reported distance outcome, not proof of intensity or adaptation.",
            unknown=sum(role(s["prescription"]) == selected_role and s["outcome"] not in REPORTED_OUTCOMES for s in sessions))
    result = {"schema_version": VERSION, "from_week": first.isoformat(), "to_week": last.isoformat(), "knowledge_as_of": cutoff,
        "metrics": metrics, "weeks": weeks, "candidate_observations": candidates, "warning_decisions": acknowledgements,
        "flagged_sessions": flagged, "session_role_unknown": sum(role(s["prescription"]) == "UNKNOWN" for s in sessions),
        "rearrangements": rearranged['changes'], "outcome_strata": outcome_strata(weeks),
        "target_decisions": targets['decisions'],
        "chronology": {kind: sum(w["chronology"] == kind for w in weeks) for kind in sorted({w["chronology"] for w in weeks})},
        "computation": {"observed_transactions": len(durations), "minimum_ns": min(durations) if durations else None,
            "maximum_ns": max(durations) if durations else None, "median_ns": str(median_ns) if median_ns is not None else None,
            "legacy_records_without_timing": missing_timing, "scope": "Enclosing computation/write transactions, deduplicated by recorded transaction ID; not per-solver benchmarks."},
        "adaptation": adaptation, "causal_benefit": "NOT_ESTABLISHED",
        "interpretation": "Descriptive observations only. Comparison design and longer follow-up are required to establish coaching benefit. Unknown evidence is never zero or a missed session.",
        "identity_policy": "Selected immutable closeouts and frozen source identities at the knowledge cutoff; no live alias substitutions."}
    return {**result, "report_hash": availability.digest(result)}


def fitness_observations(db, snapshots, cutoff, first, last):
    """Read both saved G5 profiles and the G5 state embedded in G6; never fit."""
    captured = []
    if wi.table(db, 'fitness_snapshots'):
        for row in db.execute('SELECT * FROM fitness_snapshots ORDER BY rowid'):
            if any(wi.stamp(row[key]) > wi.stamp(cutoff) for key in ('created_at', 'event_utc', 'knowledge_utc')):
                continue
            captured.append({'snapshot_id': row['id'], 'created_at': row['created_at'], 'source_kind': 'G5',
                'state': fitness.unpack(row['result']), 'source_url': f"/api/fitness/snapshots/{row['id']}"})
    for row, result in snapshots.values():
        captured.append({'snapshot_id': row['id'], 'created_at': row['created_at'], 'source_kind': 'G6',
            'state': result['fitness'], 'source_url': f"/api/snapshots/{row['id']}"})
    selected, identical = {}, defaultdict(list)
    for entry in captured:
        state = entry['state']
        week = week_of((wi.stamp(state['event_cutoff']) - timedelta(microseconds=1)).isoformat())
        if not first <= week <= last:
            continue
        kind = fm_snapshots.AS_KNOWN if state['time_basis'] == 'AS_KNOWN' else state['time_basis']
        key = (week, state['config_version'], state['lineage']['upstream']['g4'], state['code_sha256'], kind)
        order = (wi.stamp(state['event_cutoff']), wi.stamp(state['knowledge_cutoff']), wi.stamp(entry['created_at']), entry['source_url'])
        # G6 adds workload provenance to its embedded G5 state. Match the saved
        # CS evidence and estimator inputs, not unrelated workload cache hashes.
        identity = availability.digest({**{k: state[k] for k in ('event_cutoff', 'knowledge_cutoff', 'time_basis',
            'config_version', 'code_sha256', 'cs_candidate')},
            'model_code': state['lineage']['upstream']['g4'], 'model_input_hash': state['lineage']['g4_input_hash']})
        identical[identity].append({**{k: entry[k] for k in ('snapshot_id', 'created_at', 'source_kind', 'source_url')},
            'state_hash': availability.digest(state)})
        if key not in selected or order > selected[key][0]:
            selected[key] = (order, entry, identity)
    rows = []
    for (week, _, _, _, kind), (_, entry, identity) in sorted(selected.items()):
        state = entry['state']
        for window in state['cs_candidate']['windows']:
            primary = window['primary']
            rows.append({'week': week, 'observed_at': state['event_cutoff'], 'known_at': entry['created_at'],
                'snapshot_id': entry['snapshot_id'], 'snapshot_kind': kind, 'source_kind': entry['source_kind'],
                'estimate_state_hash': identity, 'state_hash': availability.digest(state),
                'sources': identical[identity], 'config_version': state['config_version'],
                'model_code': state['lineage']['upstream']['g4'], 'fitness_code': state['code_sha256'], 'window_days': window['days'],
                'cs_mps': str(primary['cs_mps']) if primary.get('cs_mps') is not None else None,
                'status': primary['status'], 'flags': primary['flags'], 'personal_validity': 'NOT_VALIDATED',
                'source_url': entry['source_url']})
    return rows


def recorded_races(db, weeks, snapshots, identities, identity_evidence, cutoff, first, last):
    frozen_links, current_links = [], []
    for week in weeks:
        for actual in week['race_actuals']:
            frozen_links.append({'week': week['week'], 'activity_id': actual['activity_id'],
                'race_date': wi.stamp(actual['start_utc']).astimezone(ZONE).date().isoformat(),
                'canonical_version_id': actual['canonical_version_id'], 'source_version_id': actual['source_version_id'],
                'workout_tokens': actual['workout_tokens'], 'distance_m': actual['distance_m'],
                'elapsed_seconds': actual['measures'].get('elapsed_seconds'), 'observed_at': actual['end_utc'],
                'source_url': week['source_url'], 'activity_url': actual['source_url'],
                'link_basis': 'FROZEN_PLAN_OR_CLOSEOUT_LINK', 'known_at': None})
    policies = {}
    for policy in records(db, 'taper_policies', cutoff):
        policies[policy['race_event']['local_date']] = policy
    for policy in policies.values():
        link = policy['race_link']
        if not link or not first <= week_of(link['start_utc']) <= last:
            continue
        frozen = snapshots.get(link['snapshot_id'])
        actual = next((a for a in frozen[1]['planner']['actuals'] if a['activity_id'] == link['activity_id']
            and a['canonical_version_id'] == link['canonical_version_id']
            and a['source_version_id'] == link['source_version_id']
            and a['workout_tokens'] == link['workout_tokens']), None) if frozen else None
        identity_evidence.append({'taper_policy': policy['version_id'], 'workout_tokens': link['workout_tokens']})
        current_links.append({'week': week_of(link['start_utc']), 'activity_id': link['activity_id'],
            'race_date': policy['race_event']['local_date'],
            'canonical_version_id': link['canonical_version_id'], 'source_version_id': link['source_version_id'],
            'workout_tokens': link['workout_tokens'], 'distance_m': link['actual_distance_m'],
            'elapsed_seconds': actual['measures'].get('elapsed_seconds') if actual else None,
            'observed_at': link['end_utc'], 'known_at': link['linked_at'],
            'source_url': f"/api/taper/policies/{policy['version_id']}",
            'activity_url': f"/api/snapshots/{link['snapshot_id']}/activities/{link['activity_id']}",
            'link_basis': 'LATEST_RECORDED_POLICY_LINK', 'snapshot_evidence': 'AVAILABLE' if actual else 'UNAVAILABLE'})
    for row in frozen_links + current_links:
        identities.add(row['workout_tokens'])
    historical, candidates = [], []
    for row in frozen_links:
        policy = policies.get(row['race_date'])
        link = policy['race_link'] if policy else None
        if policy and (not link or identities.root(link['workout_tokens'][0]) != identities.root(row['workout_tokens'][0])):
            historical.append({**row, 'link_status': 'SUPERSEDED' if link else 'WITHDRAWN',
                'current_policy_url': f"/api/taper/policies/{policy['version_id']}",
                'accounting_status': 'PRESERVED_HISTORICAL_ACCOUNTING'})
        else:
            candidates.append(row)
    candidates.extend(current_links)
    groups = defaultdict(list)
    for row in candidates:
        groups[identities.root(row['workout_tokens'][0])].append(row)
    result = []
    for identity, evidence in sorted(groups.items()):
        # Policies are appended after the frozen plan rows. This only chooses a
        # descriptive race source; it never changes the closeout's accounting.
        selected = evidence[-1]
        week = next((w for w in weeks if w['week'] == selected['week']), None)
        applied = bool(week and any(identities.root(a['workout_tokens'][0]) == identity for a in week['race_actuals']))
        accounting = 'EXCLUDED_IN_SELECTED_ACCOUNTING' if applied else 'NOT_APPLIED_TO_SELECTED_CLOSEOUT' if week and week['closeout_id'] else 'NOT_APPLIED_TO_SELECTED_PLAN'
        result.append({**selected, 'workout_identity': identity, 'link_evidence': evidence,
            'accounting_status': accounting,
            'qualification': 'EXPLICIT_RACE_LINK; comparison eligibility is assessed separately from the link.'})
    return result, historical


def benchmark_observation(store, snapshot_id, observation_id):
    value = next((o for o in forecast_validation.selectable(store, snapshot_id) if o['observation_id'] == observation_id), None)
    if value is None:
        raise KeyError('Frozen observation not found in this snapshot.')
    return {**value, 'snapshot_id': snapshot_id,
        'activity_url': f"/api/snapshots/{snapshot_id}/activities/{value['ref']['activity_id']}"}


def observations(db, weeks, cutoff, first, last):
    identities, snapshots, versions, identity_evidence, retractions = Identities(), {}, [], [], []
    if wi.table(db, "fm_snapshots"):
        for row in db.execute("SELECT * FROM fm_snapshots ORDER BY rowid"):
            if any(wi.stamp(row[k]) > wi.stamp(cutoff) for k in ("created_at", "knowledge_cutoff", "event_cutoff")):
                continue
            result = fitness.unpack(row["result"])
            header = fm_snapshots.header(row)
            order = (wi.stamp(row["knowledge_cutoff"]), wi.stamp(row["created_at"]), len(snapshots))
            snapshots[row["id"]] = (dict(row), result)
            for actual in result["planner"]["actuals"]:
                identities.add(actual["workout_tokens"])
                identity_evidence.append({"snapshot_id": row["id"], "workout_tokens": actual["workout_tokens"]})
                versions.append((order, actual, header))
            for kind in ("excluded", "unassigned", "processing_gaps"):
                for excluded in result["planner"].get(kind, []):
                    if excluded.get("activity_id") is not None:
                        retractions.append((order, excluded, header))
    races, historical_races = recorded_races(db, weeks, snapshots, identities, identity_evidence, cutoff, first, last)
    selected = {}
    for order, actual, header in sorted(versions, key=lambda item: item[0]):
        key = identities.root(actual["workout_tokens"][0])
        selected[key] = (actual, header, order)
    excluded = []
    for order, exclusion, header in retractions:
        for key, (actual, _, selected_order) in list(selected.items()):
            if (exclusion["activity_id"] in actual["identity"]["member_ids"] and order > selected_order
                    and wi.stamp(header['event_cutoff']) >= wi.stamp(actual['end_utc'])):
                del selected[key]
                excluded.append({"activity_id": exclusion["activity_id"], "reason": "LATER_SNAPSHOT_EXCLUDES_PREVIOUS_ACTUAL",
                    "evidence": exclusion, "source_url": f"/api/snapshots/{header['id']}/planner"})
    # Latest recorded source identity is selected before period filtering, so a
    # corrected start or donor merge cannot leave an older copy in this range.
    selected = {key: pair[:2] for key, pair in selected.items() if first <= week_of(pair[0]["start_utc"]) <= last}
    members = {member: key for key, (actual, _) in selected.items() for member in actual["identity"]["member_ids"]}
    benchmarks, unpacked = [], {}
    for key, (actual, header) in sorted(selected.items()):
        snapshot_id = header["id"]
        if snapshot_id not in unpacked:
            unpacked[snapshot_id] = fitness.unpack(snapshots[snapshot_id][0]["inputs"])
        candidates = [o for o in unpacked[snapshot_id]["observations"]
            if o["ref"]["activity_id"] == actual["activity_id"] and o["canonical_version_id"] == actual["canonical_version_id"]
            and o["candidate"]["kind"] == "WHOLE_ACTIVITY"]
        qualified = [o for o in candidates if o["qualification"]["comparison_eligible"] and not o["unavailable_reasons"]]
        if not qualified:
            excluded.append({"activity_id": actual["activity_id"], "reason": "NO_QUALIFIED_WHOLE_WORKOUT_BENCHMARK",
                "source_url": f"/api/snapshots/{snapshot_id}/activities/{actual['activity_id']}"})
            continue
        # A whole workout is one outcome even when several source-distance selectors cite it.
        observation = min(qualified, key=lambda o: o["id"])
        compact = forecast_validation.compact_observation(observation)
        provenance, qualification = compact["provenance"], compact["qualification"]
        declaration = qualification["qualification"]
        benchmarks.append({"workout_identity": key, "activity_id": actual["activity_id"], "observed_at": actual["end_utc"],
            "known_at": header["created_at"], "snapshot_id": snapshot_id, "observation_id": observation["id"],
            "canonical_version_id": actual["canonical_version_id"], "source_version_id": actual["source_version_id"],
            "distance_m": exact_text(Fraction(compact["distance_m"])), "elapsed_seconds": compact["elapsed_coordinate_s"],
            "category": provenance["category"], "protocol": provenance.get("protocol"),
            "rest_state": declaration.get("rest_state", "UNKNOWN"), "control_state": declaration.get("control_state", "UNKNOWN"),
            "qualification": qualification, "snapshot_kind": header["kind"],
            "source_url": f"/coaching-outcomes/observations/{snapshot_id}/{observation['id']}",
            "observation_url": f"/api/coaching-outcomes/observations/{snapshot_id}/{observation['id']}",
            "activity_url": f"/api/snapshots/{snapshot_id}/activities/{actual['activity_id']}"})
    fitness_rows = fitness_observations(db, snapshots, cutoff, first, last)
    context = fitness_recovery.records_at(db, cutoff, cutoff) if db is not None else []
    subjective, reports, reported_workouts = [], [], set()
    for value in context:
        if value["kind"] not in ("post_run", "preweek"):
            continue
        identity = members.get(value.get("activity_id"))
        week = value.get("week") if value["kind"] == "preweek" else week_of(selected[identity][0]["start_utc"]) if identity else None
        if week is None or not first <= week <= last:
            continue
        if identity and not value.get('missing_reason'):
            reported_workouts.add(identity)
        source_url = f"/api/context/records/{value['record_id']}?as_of={cutoff.replace('+', '%2B')}"
        reports.append({"week": week, "record_id": value["record_id"], "version_id": value["version_id"],
            "kind": value["kind"], "activity_id": value.get("activity_id"), "reported_at": value["reported_at"],
            "known_at": value["known_at"], "source_url": source_url, "notes": value.get("notes"),
            "attention": value.get("attention"), "missing_reason": value.get("missing_reason")})
        for metric in ("rpe", "fatigue", "soreness"):
            rating = value.get("ratings", {}).get(metric)
            if rating:
                subjective.append({"week": week, "record_id": value["record_id"], "version_id": value["version_id"],
                    "workout_identity": identity,
                    "kind": value["kind"], "source": value["source"], "metric": metric, "scale_version": rating["scale_version"],
                    "scale": rating["scale_definition"], "value": rating["value"], "observed_at": value["reported_at"],
                    "known_at": value["known_at"], "source_url": source_url})
    latest_ratings = {}
    for row in sorted(subjective, key=lambda r: (wi.stamp(r['observed_at']), wi.stamp(r['known_at']), r['record_id'])):
        key = (row['workout_identity'] if row['kind'] == 'post_run' else row['week'], row['kind'], row['source'], row['metric'], row['scale_version'])
        if key in latest_ratings:
            excluded.append({'reason': 'EARLIER_RATING_FOR_SAME_WORKOUT_OR_WEEK', 'record_id': latest_ratings[key]['record_id'],
                'source_url': latest_ratings[key]['source_url']})
        latest_ratings[key] = row
    subjective = list(latest_ratings.values())
    subjective_series = series(subjective, ('kind', 'source', 'metric', 'scale_version'), 'value')
    for group in subjective_series:
        denominator = len(selected) if group['group']['kind'] == 'post_run' else len(weeks)
        group.update(denominator=denominator, unknown=denominator-group['n'],
            denominator_basis='Accepted independent workouts in saved snapshots.' if group['group']['kind'] == 'post_run' else 'Selected calendar weeks.')
    return {"identity_evidence": identity_evidence, "benchmarks": benchmarks, "benchmark_series": series(benchmarks,
                ("distance_m", "category", "protocol", "rest_state", "control_state"), "elapsed_seconds"),
        "fitness_estimates": fitness_rows, "fitness_stability": series(fitness_rows,
            ("config_version", "model_code", "fitness_code", "window_days", "snapshot_kind"), "cs_mps"),
        "subjective": subjective, "subjective_series": subjective_series,
        "feedback_reports": reports, "feedback_coverage": rate(len(reported_workouts), len(selected),
            "Accepted independent running workouts with a nonmissing post-run report / accepted workouts in saved snapshots. Notes alone do not establish a numeric rating; this is not an assertion of complete import coverage.", unknown=len(selected) - len(reported_workouts)),
        "recorded_races": races, "historical_race_accounting": historical_races, "exclusions": excluded,
        "methods": {"benchmarks": "One latest frozen whole-workout source per recorded identity, same distance/category/protocol and rest/control declarations. Qualification is recorded evidence, not external validation.",
            "fitness": "Latest event cutoff per week/config/model/mode, then latest known saved state. Includes G5 captures and G6-embedded states; identical saved CS evidence retains both sources and counts once. Compare matching model, lookback and mode only. CS is an unvalidated candidate, not measured physiological improvement.",
            "subjective": "Latest revision known at the cutoff, then latest reported rating per workout (or preweek), source, metric and scale. Compare identical source/kind/metric/scale only. All accepted workouts or selected weeks form the denominator; absent ratings remain unknown.",
            "difference": "Last minus first observed value; no adjustment for confounding and no causal attribution."}}


def series(rows, fields, measurement):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row.get(field) for field in fields)].append(row)
    result = []
    for key, values in sorted(groups.items(), key=lambda item: str(item[0])):
        values.sort(key=lambda r: (wi.stamp(r["observed_at"]), wi.stamp(r["known_at"]), r["source_url"]))
        known = [(r, Fraction(str(r[measurement]))) for r in values if r[measurement] is not None]
        difference = exact_text(known[-1][1] - known[0][1]) if len(known) > 1 else None
        result.append({"group": dict(zip(fields, key)), "measurement": measurement, "n": len(known),
            "unknown": len(values) - len(known), "first": exact_text(known[0][1]) if known else None,
            "last": exact_text(known[-1][1]) if known else None, "last_minus_first": difference,
            "minimum": exact_text(min(n for _, n in known)) if known else None,
            "maximum": exact_text(max(n for _, n in known)) if known else None,
            "status": "OBSERVED_DIFFERENCE" if difference is not None else "NEED_TWO_COMPARABLE_OBSERVATIONS",
            "observations": values})
    return result


def exact_text(value):
    denominator = value.denominator
    for divisor in (2, 5):
        while denominator % divisor == 0:
            denominator //= divisor
    if denominator != 1:
        return str(value)
    with localcontext() as ctx:
        ctx.prec = max(400, len(str(abs(value.numerator))) + len(str(value.denominator)) + 1)
        return format(Decimal(value.numerator) / Decimal(value.denominator), 'f')

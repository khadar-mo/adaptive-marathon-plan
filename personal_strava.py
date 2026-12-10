"""Transient, single-player Strava activity view.

This module deliberately does not use the application's durable Store or
Archive. It asks the existing local CLI client for the runner's own recent
activities and returns only a request-scoped view.
"""
from datetime import datetime, timezone
from html import escape
import math

import runs
import views


MAX_LIMIT = 10
SCOPE = "PERSONAL_SINGLE_PLAYER"
RETENTION = "REQUEST_ONLY"


def _number(value, name):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise runs.ConnectionProblem(f"Strava activity list: unexpected {name}. Check provider availability and retry.",
                                     code="UNSUPPORTED")
    return value


def _activity(activity):
    activity_id = activity.get("id")
    if not isinstance(activity_id, (int, str)) or not str(activity_id).isdigit():
        raise runs.ConnectionProblem("Strava activity list: unexpected activity ID. Check provider availability and retry.",
                                     code="UNSUPPORTED")
    name = activity.get("name")
    start = activity.get("start_date_local")
    if name is not None and not isinstance(name, str):
        raise runs.ConnectionProblem("Strava activity list: unexpected activity name. Check provider availability and retry.",
                                     code="UNSUPPORTED")
    if start is not None and not isinstance(start, str):
        raise runs.ConnectionProblem("Strava activity list: unexpected activity date. Check provider availability and retry.",
                                     code="UNSUPPORTED")
    return {
        "activity_id": str(activity_id),
        "name": name or "Untitled run",
        "start_date_local": start,
        "distance_m": _number(activity.get("distance"), "distance"),
        "elapsed_seconds": _number(activity.get("elapsed_time"), "elapsed time"),
        "source_url": f"{runs.STRAVA}/activities/{activity_id}",
    }


def read(limit=10):
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"Limit must be between 1 and {MAX_LIMIT}.")
    observed_at = datetime.now(timezone.utc).isoformat()
    try:
        activities = [_activity(item) for item in runs.strava_runs(runs.load_settings(), limit)]
    except runs.ConnectionProblem as exc:
        return {
            "state": exc.code,
            "scope": SCOPE,
            "retention": RETENTION,
            "observed_at": observed_at,
            "activities": [],
            "detail": str(exc),
        }
    except (OSError, UnicodeError, ValueError):
        return {
            "state": "AUTH_REQUIRED",
            "scope": SCOPE,
            "retention": RETENTION,
            "observed_at": observed_at,
            "activities": [],
            "detail": "Strava credential setup could not be read locally. Check the local .env and token files.",
        }
    return {
        "state": "AVAILABLE",
        "scope": SCOPE,
        "retention": RETENTION,
        "observed_at": observed_at,
        "activities": activities,
    }


def page(result):
    if result["state"] != "AVAILABLE":
        body = (f'<p role="alert">{escape(result["detail"])}</p>'
                '<p>Credentials and the token remain local. This view does not write Strava data to history.</p>')
    else:
        rows = []
        for activity in result["activities"]:
            distance = "—" if activity["distance_m"] is None else f'{activity["distance_m"] / 1000:.2f} km'
            elapsed = "—" if activity["elapsed_seconds"] is None else runs.duration_text(activity["elapsed_seconds"])
            rows.append(
                f'<tr><td>{escape(activity["start_date_local"] or "Unknown")}</td>'
                f'<td>{escape(activity["name"])}</td><td>{escape(distance)}</td>'
                f'<td>{escape(elapsed)}</td><td><a href="{escape(activity["source_url"], quote=True)}">'
                'Open in Strava</a></td></tr>'
            )
        table = ('<p>No visible personal runs returned.</p>' if not rows else
                 '<div class="table-wrap"><table><thead><tr><th>Local start</th><th>Name</th>'
                 '<th>Distance</th><th>Elapsed</th><th>Source</th></tr></thead><tbody>'
                 + ''.join(rows) + '</tbody></table></div>')
        body = (f'<p>Personal single-player view observed at {escape(result["observed_at"])}.</p>'
                '<p>Data is held only for this request. Nothing is written to Garmin history, '
                'the archive, or provider-mode imports.</p>' + table)
    return views.page("Personal Strava activity", body +
                      '<p><a href="/providers">Source settings</a> · '
                      '<a href="/history">Garmin history</a></p>')

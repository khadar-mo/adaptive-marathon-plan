"""Write a planned run as a Garmin FIT workout file (warm-up, reps with pace targets, cool-down)."""
from datetime import datetime, timezone
import zlib

from garmin_fit_sdk import Encoder, Profile

from coach import engine

MESG = Profile["mesg_num"]
PACE_MARGIN = 0.03       # single-pace targets become a ±3% window on the watch


def _speed_window(paces, key):
    span = engine.pace_range(paces, key)
    if not span:
        return None
    fast, slow = span
    if fast == slow:
        fast, slow = fast * (1 - PACE_MARGIN), slow * (1 + PACE_MARGIN)
    return 1000 / slow, 1000 / fast      # metres per second, low then high


def _step(name, intensity, *, km=None, seconds=None, window=None):
    step = {"wkt_step_name": name[:15], "intensity": intensity}
    # The encoder writes the generic fields only, so values use the raw units of their
    # sub-fields: distance in centimetres, time in milliseconds, speed in millimetres per second.
    if km is not None:
        step.update(duration_type="distance", duration_value=round(km * 100000))
    elif seconds is not None:
        step.update(duration_type="time", duration_value=round(seconds * 1000))
    else:
        step.update(duration_type="open")
    if window:
        step.update(target_type="speed", target_value=0,
                    custom_target_value_low=round(window[0] * 1000), custom_target_value_high=round(window[1] * 1000))
    else:
        step.update(target_type="open")
    return step


def _repeat(first_index, count):
    return {"duration_type": "repeat_until_steps_cmplt", "duration_value": first_index, "target_value": count}


def workout_steps(session, paces):
    steps = []
    for part in session["steps"]:
        kind = part["type"]
        window = _speed_window(paces, part.get("pace"))
        if kind == "warmup":
            steps.append(_step("Warm up", "warmup", km=part["km"], window=window))
        elif kind == "cooldown":
            steps.append(_step("Cool down", "cooldown", km=part["km"], window=window))
        elif kind in ("run", "work", "race"):
            steps.append(_step({"run": "Run", "work": "Work", "race": "Race"}[kind], "active", km=part["km"], window=window))
        elif kind == "repeat":
            work, rest = part["steps"]
            first = len(steps)
            steps.append(_step("Rep", "interval", km=work["km"], window=_speed_window(paces, work.get("pace"))))
            steps.append(_step("Jog", "recovery", seconds=rest["seconds"]))
            steps.append(_repeat(first, part["count"]))
        elif kind == "strides":
            first = len(steps)
            steps.append(_step("Stride", "interval", seconds=part["seconds"]))
            steps.append(_step("Walk back", "recovery", seconds=60))
            steps.append(_repeat(first, part["count"]))
    return steps


def encode(session, paces, when=None):
    """FIT bytes for one run session. Copy the file to the watch's GARMIN/NewFiles folder to load it."""
    if session["sport"] != "run":
        raise ValueError("Only runs can be exported as watch workouts.")
    steps = workout_steps(session, paces)
    encoder = Encoder()
    when = when or datetime.now(timezone.utc)
    # Watches tell workouts apart by (type, manufacturer, product, serial number), so the serial must differ per file.
    serial = zlib.crc32(repr((session["kind"], session["km"], steps, when.isoformat())).encode()) or 1
    encoder.on_mesg(MESG["FILE_ID"], {"type": "workout", "manufacturer": "development", "product": 0,
                                      "serial_number": serial, "time_created": when})
    encoder.on_mesg(MESG["WORKOUT"], {"wkt_name": f"{session['title']} {session['km']:g} km"[:40], "sport": "running",
                                      "num_valid_steps": len(steps)})
    for index, step in enumerate(steps):
        encoder.on_mesg(MESG["WORKOUT_STEP"], {"message_index": index, **step})
    return bytes(encoder.close())

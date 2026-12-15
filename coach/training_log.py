"""One list of runs from Strava, Garmin and uploaded FIT files, with overlaps counted once."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta

SAME_RUN_SECONDS = 300


@dataclass
class Run:
    day: date
    start: datetime          # local wall-clock start
    km: float
    moving_s: float | None
    name: str
    source: str              # "strava", "garmin", "fit" or a "+"-joined pair
    strava_id: int | None = None
    other_id: str | None = None
    is_race: bool = False
    avg_hr: float | None = None

    @property
    def pace(self):
        return self.moving_s / self.km if self.moving_s and self.km else None


def _local(text):
    return datetime.fromisoformat(text.replace("Z", "").replace(" ", "T").split(".")[0])


def strava_runs(db):
    rows = db.execute("SELECT * FROM strava_runs WHERE distance_m > 0 ORDER BY start_local")
    return [Run(date.fromisoformat(r["local_date"]), _local(r["start_local"]), r["distance_m"] / 1000, r["moving_s"],
                r["name"] or "Run", "strava", strava_id=r["id"], is_race=bool(r["is_race"]), avg_hr=r["avg_hr"])
            for r in rows]


def garmin_runs(db):
    rows = db.execute("SELECT * FROM garmin_runs WHERE distance_m > 0 ORDER BY start_local")
    return [Run(date.fromisoformat(r["local_date"]), _local(r["start_local"]), r["distance_m"] / 1000, r["moving_s"],
                r["name"] or "Run", r["source"], other_id=r["id"], avg_hr=r["avg_hr"]) for r in rows]


def merge(primary, others):
    """The same run often arrives twice (Garmin uploads to Strava). Same start (±5 min) and distance (±15%) ⇒ one run."""
    merged = list(primary)
    by_day = {}
    for run in merged:
        by_day.setdefault(run.day, []).append(run)
    for run in others:
        twin = None
        for offset in (0, -1, 1):   # a midnight start may land on the neighbouring local date
            twin = next((other for other in by_day.get(run.day + timedelta(days=offset), ())
                         if abs((other.start - run.start).total_seconds()) <= SAME_RUN_SECONDS
                         and abs(other.km - run.km) <= 0.15 * max(other.km, run.km) and run.source not in other.source), None)
            if twin:
                break
        if twin:
            twin.other_id, twin.source = twin.other_id or run.other_id, f"{twin.source}+{run.source}"
        else:
            merged.append(run)
            by_day.setdefault(run.day, []).append(run)
    return sorted(merged, key=lambda run: run.start)


def load(db):
    return merge(strava_runs(db), garmin_runs(db))


def best_efforts(db):
    result = {}
    for row in db.execute("SELECT run_id, name, distance_m, elapsed_s FROM strava_best_efforts"):
        result.setdefault(row["run_id"], []).append((row["name"], row["distance_m"], row["elapsed_s"]))
    return result

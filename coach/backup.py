"""Consistent copy of the plan database, safe while the app is running (SQLite's online backup).

    python -m coach.backup SOURCE DESTINATION
"""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def backup(source, destination):
    source, destination = Path(source), Path(destination)
    if not source.is_file():
        raise SystemExit(f"No database at {source}.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".partial")
    partial.unlink(missing_ok=True)
    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src, closing(sqlite3.connect(partial)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("The copy failed its integrity check; nothing was replaced.")
    partial.chmod(0o600)
    partial.replace(destination)
    return destination


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(f"Copied to {backup(sys.argv[1], sys.argv[2])}")

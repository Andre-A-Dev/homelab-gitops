#!/usr/bin/env python3
"""
backfill_eures_places.py

One-time script: the ort of EURES jobs stored before the monitor cleaned it
up. Austrian NUTS-3 codes (AT130, ...) become their region name
(AT_NUTS3_REGIONS), place names in capitals ('S-HERTOGENBOSCH) their usual
spelling (place_case), both the way job-monitor.py does it; no API calls.

Run once on Mnemosyne, in the monitor's image (DB mount):
    docker compose run --rm jobiris-monitor python3 /app/backfill_eures_places.py --dry-run
    docker compose run --rm jobiris-monitor python3 /app/backfill_eures_places.py

Safe to re-run: rows already cleaned up stay unchanged.
"""

import argparse
import importlib.util
import os
import re
import sqlite3
from pathlib import Path

# job-monitor.py has a hyphen in its name, so it cannot be imported directly
_spec = importlib.util.spec_from_file_location(
    "job_monitor", Path(__file__).resolve().with_name("job-monitor.py"))
jm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jm)

MORE_SUFFIX = re.compile(r"^(.*?)( \(\+\d+ more\))?$")  # "APELDOORN (+2 more)"


def clean_ort(ort: str) -> str:
    place, more = MORE_SUFFIX.match(ort).groups()
    if place in jm.AT_NUTS3_REGIONS:
        place = jm.AT_NUTS3_REGIONS[place][0]
    return jm.place_case(place) + (more or "")


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean up the ort of stored EURES jobs")
    parser.add_argument(
        "--db", type=Path,
        default=Path(os.environ.get("JOBIRIS_DB", str(jm.DEFAULT_DB))),
        help="Path to the SQLite database",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print the changes without writing them",
    )
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    rows = conn.execute(
        "SELECT refnr, ort FROM seen_jobs WHERE refnr LIKE ? AND ort IS NOT NULL",
        (f"{jm.EURES_REFNR_PREFIX}%",),
    ).fetchall()
    changes = [(refnr, ort, clean_ort(ort)) for refnr, ort in rows]
    changes = [c for c in changes if c[1] != c[2]]
    print(f"Found {len(rows)} EURES entries, {len(changes)} to clean up")

    for refnr, old, new in changes:
        print(f"  {refnr:<45} {old} → {new}")
        if not args.dry_run:
            conn.execute("UPDATE seen_jobs SET ort = ? WHERE refnr = ?", (new, refnr))
    if not args.dry_run:
        conn.commit()

    conn.close()
    verb = "would update" if args.dry_run else "updated"
    print(f"\nDone: {len(changes)} {verb}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""
backfill_at_regions.py

One-time script: region names for the Austrian EURES jobs stored while the
monitor kept their NUTS-3 code (AT130, ...) as ort. Maps each code the way
job-monitor.py does (AT_NUTS3_REGIONS); no API calls.

Run once on Mnemosyne, in the monitor's image (DB mount):
    docker compose run --rm jobiris-monitor python3 /app/backfill_at_regions.py --dry-run
    docker compose run --rm jobiris-monitor python3 /app/backfill_at_regions.py

Safe to re-run: only rows whose ort is still a known Austrian NUTS-3 code
change.
"""

import argparse
import importlib.util
import os
import sqlite3
from pathlib import Path

# job-monitor.py has a hyphen in its name, so it cannot be imported directly
_spec = importlib.util.spec_from_file_location(
    "job_monitor", Path(__file__).resolve().with_name("job-monitor.py"))
jm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jm)


def main() -> int:
    parser = argparse.ArgumentParser(description="Replace Austrian NUTS-3 codes in ort")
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
    codes = list(jm.AT_NUTS3_REGIONS)
    rows = conn.execute(
        f"SELECT refnr, ort FROM seen_jobs WHERE ort IN ({','.join('?' * len(codes))})",
        codes,
    ).fetchall()
    print(f"Found {len(rows)} entries with an Austrian NUTS-3 code as ort")

    for refnr, code in rows:
        region = jm.AT_NUTS3_REGIONS[code][0]
        print(f"  {refnr:<45} {code} → {region}")
        if not args.dry_run:
            conn.execute("UPDATE seen_jobs SET ort = ? WHERE refnr = ?", (region, refnr))
    if not args.dry_run:
        conn.commit()

    conn.close()
    verb = "would update" if args.dry_run else "updated"
    print(f"\nDone: {len(rows)} {verb}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

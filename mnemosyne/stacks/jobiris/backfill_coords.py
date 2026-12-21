#!/usr/bin/env python3
"""
backfill_coords.py

One-time script: coordinates and home distance for the EURES jobs stored
before the monitor geocoded them. Fetches each job's EURES detail again and
places it the way job-monitor.py does (locate_eures_job).

Run once on Mnemosyne, in the monitor's image (DB mount, config, requests):
    docker compose run --rm jobiris-monitor python3 /app/backfill_coords.py --dry-run
    docker compose run --rm jobiris-monitor python3 /app/backfill_coords.py

Safe to re-run - only updates EURES rows where lat is still NULL. Jobs whose
detail is gone (expired) are skipped.
"""

import argparse
import importlib.util
import logging
import os
import sqlite3
import time
from pathlib import Path

# job-monitor.py has a hyphen in its name, so it cannot be imported directly
_spec = importlib.util.spec_from_file_location(
    "job_monitor", Path(__file__).resolve().with_name("job-monitor.py"))
jm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jm)


def main() -> int:
    parser = argparse.ArgumentParser(description="Geocode stored EURES jobs")
    parser.add_argument(
        "--config", type=Path,
        default=Path(os.environ.get("JOBIRIS_CONFIG", str(jm.DEFAULT_CONFIG))),
        help="Path to search-profiles.yaml (home coordinates)",
    )
    parser.add_argument(
        "--db", type=Path,
        default=Path(os.environ.get("JOBIRIS_DB", str(jm.DEFAULT_DB))),
        help="Path to the SQLite database",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print the coordinates without writing them",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    home = jm.load_config(args.config).get("home", {})
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT refnr, titel, ort, land FROM seen_jobs "
        "WHERE refnr LIKE ? AND lat IS NULL",
        (f"{jm.EURES_REFNR_PREFIX}%",),
    ).fetchall()
    print(f"Found {len(rows)} EURES entries without coordinates")

    updated = failed = 0
    for row in rows:
        refnr = row["refnr"]
        detail = jm.fetch_eures_detail(refnr.removeprefix(jm.EURES_REFNR_PREFIX))
        time.sleep(jm.REQUEST_DELAY)
        if not detail:
            print(f"  ✗ {refnr:<45} → no detail (expired?)")
            failed += 1
            continue

        job = {"titel": row["titel"], "ort": row["ort"], "land": row["land"]}
        locations = jm.eures_profile(detail).get("locations") or []
        if not jm.locate_eures_job(conn, job, locations, home.get("lat"), home.get("lon")):
            print(f"  ✗ {refnr:<45} → {row['ort']} ({row['land']}): not placed")
            failed += 1
            continue

        print(f"  ✓ {refnr:<45} → {row['ort']} ({row['land']}): "
              f"{job['lat']:.4f}, {job['lon']:.4f}, {job.get('distance_home')}")
        if not args.dry_run:
            conn.execute(
                "UPDATE seen_jobs SET lat = ?, lon = ?, distance_home_km = ?, distance_home = ? "
                "WHERE refnr = ?",
                (job["lat"], job["lon"], job.get("distance_home_km"),
                 job.get("distance_home"), refnr),
            )
            conn.commit()
        updated += 1

    conn.close()
    verb = "would update" if args.dry_run else "updated"
    print(f"\nDone: {updated} {verb}, {failed} failed/skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

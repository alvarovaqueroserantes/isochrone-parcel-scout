"""Write a compact airport-by-airport status report from the local SQLite store."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "airport-parcels.sqlite3"
EXPECTED_MINUTES = (15, 30, 45, 60)
TOLERANCE_M = 10.0


def _load_points() -> list[dict]:
    points = []
    for filename in ("airports.json", "projects.json"):
        points.extend(json.loads((ROOT / "data" / filename).read_text(encoding="utf-8")))
    return points


def _source_map() -> dict[str, str]:
    adapters = json.loads((ROOT / "data" / "parcel-source-adapters.json").read_text(encoding="utf-8"))
    result: dict[str, str] = {}
    for source in adapters.get("active_sources", []):
        for airport_id in source.get("airport_ids", []):
            result[airport_id] = source["id"]
    return result


def _candidate_source_map() -> dict[str, str]:
    adapters = json.loads((ROOT / "data" / "parcel-source-adapters.json").read_text(encoding="utf-8"))
    result: dict[str, str] = {}
    for source in adapters.get("candidates_not_enabled", []):
        for airport_id in source.get("airport_ids", []):
            result[airport_id] = source["id"]
    return result


def _run_details(con: sqlite3.Connection, airport_id: str) -> tuple[dict | None, dict | None]:
    latest = con.execute("""
        SELECT run_id,status,source_id,completed_at,matched_feature_count,relation_count
        FROM extraction_runs WHERE airport_id=? ORDER BY run_id DESC LIMIT 1
    """, (airport_id,)).fetchone()
    running = con.execute("""
        SELECT run_id,status,source_id,completed_at,matched_feature_count,relation_count
        FROM extraction_runs WHERE airport_id=? AND status='running' ORDER BY run_id DESC LIMIT 1
    """, (airport_id,)).fetchone()
    last_complete = con.execute("""
        SELECT run_id,status,source_id,completed_at,matched_feature_count,relation_count
        FROM extraction_runs WHERE airport_id=? AND status='completed'
        ORDER BY run_id DESC LIMIT 1
    """, (airport_id,)).fetchone()
    def as_dict(row):
        return dict(row) if row else None
    return as_dict(running or latest), as_dict(last_complete)


def _current_counts(con: sqlite3.Connection, airport_id: str) -> tuple[int, dict[int, int]]:
    contours = con.execute("""
        SELECT threshold_minutes FROM isochrone_contours
        WHERE airport_id=? AND tolerance_m=?
    """, (airport_id, TOLERANCE_M)).fetchall()
    thresholds = {int(row[0]) for row in contours}
    counts: dict[int, int] = {}
    for minutes in EXPECTED_MINUTES:
        count = con.execute("""
            SELECT COUNT(DISTINCT i.parcel_id)
            FROM parcel_intersections i
            JOIN isochrone_contours c
              ON c.airport_id=i.airport_id
             AND c.threshold_minutes=i.threshold_minutes
             AND c.tolerance_m=i.tolerance_m
             AND c.geometry_hash=i.geometry_hash
            WHERE i.airport_id=? AND i.threshold_minutes=? AND i.tolerance_m=?
        """, (airport_id, minutes, TOLERANCE_M)).fetchone()[0]
        counts[minutes] = int(count)
    return len(thresholds.intersection(EXPECTED_MINUTES)), counts


def _parcel_status(latest: dict | None, last_complete: dict | None,
                   has_active_source: bool, has_candidate_source: bool,
                   contour_count: int, origin_disabled: bool) -> str:
    if origin_disabled:
        return "Routing origin disabled"
    if latest and latest["status"] == "running":
        return "Extraction in progress"
    if latest and latest["status"] == "isochrones_only" and contour_count == len(EXPECTED_MINUTES):
        if has_active_source:
            return "Isochrones ready; available source not yet queried"
        if has_candidate_source:
            return "Isochrones ready; candidate source not yet queried"
        return "Isochrones ready; no parcel source"
    if not has_active_source:
        if contour_count == len(EXPECTED_MINUTES) and has_candidate_source:
            return "Isochrones ready; candidate source not yet queried"
        if latest and latest["status"] == "no_source" and contour_count == len(EXPECTED_MINUTES):
            return "Isochrones ready; no parcel source"
        return "Candidate source not enabled" if has_candidate_source else "No parcel source"
    if latest and latest["status"] == "completed" and contour_count == len(EXPECTED_MINUTES):
        return "Complete extraction"
    if last_complete:
        return "Last complete extraction retained; recent attempt pending/failed"
    if latest and latest["status"] == "failed":
        return "Failed; no complete extraction published"
    return "Pending"


def build_report() -> str:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Local database not found: {DB_PATH}")
    points = _load_points()
    sources = _source_map()
    candidate_sources = _candidate_source_map()
    origin_rows = json.loads((ROOT / "data" / "airport-routing-origins.json").read_text(encoding="utf-8"))
    origins = {row["airport_id"]: row for row in origin_rows.get("origins", [])}
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    summaries = []
    for point in points:
        airport_id = point["id"]
        latest, last_complete = _run_details(con, airport_id)
        contour_count, per_time = _current_counts(con, airport_id)
        source_id = sources.get(airport_id, "")
        candidate_source_id = candidate_sources.get(airport_id, "")
        origin = origins.get(airport_id, {})
        status = _parcel_status(
            latest, last_complete, bool(source_id), bool(candidate_source_id), contour_count,
            origin.get("routing_enabled") is False,
        )
        latest_source = (latest or {}).get("source_id") or source_id or candidate_source_id or "—"
        if latest and latest["status"] == "failed" and last_complete:
            latest_source += " (last attempt failed)"
        summaries.append({
            "id": airport_id,
            "name": point.get("name", ""),
            "country": point.get("country", ""),
            "kind": point.get("status", "project" if "status" not in point else ""),
            "isochrones": contour_count,
            "status": status,
            "source": latest_source,
            "latest_run": (latest or {}).get("run_id", "—"),
            "counts": per_time,
        })
    con.close()

    totals = Counter(row["status"] for row in summaries)
    complete_iso = sum(row["isochrones"] == len(EXPECTED_MINUTES) for row in summaries)
    lines = [
        "# Airport coverage status",
        "",
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} from the local SQLite store.",
        "",
        f"Airports and projects: **{len(summaries)}** · isochrones 15/30/45/60 stored: **{complete_iso}/{len(summaries)}** · extraction states: **{dict(totals)}**.",
        "",
        "Each count is the number of unique parcels that touch the threshold boundary or lie within 10 m of it. The table does not represent all parcels inside the isochrone nor complete national coverage. An extraction in progress is not presented as published.",
        "",
        "| ID | Country | Airport / project | Point status | Isochrones | Parcel extraction | Source / latest attempt | Parcels 15 / 30 / 45 / 60 |",
        "|---|---|---|---|---:|---|---|---:|",
    ]
    for row in summaries:
        counts = row["counts"]
        count_text = " / ".join(f"{counts[t]:,}" for t in EXPECTED_MINUTES)
        lines.append(
            f"| {row['id']} | {row['country']} | {row['name'].replace('|', '/')} | {row['kind']} | "
            f"{row['isochrones']}/4 | {row['status']} | {row['source']} · run {row['latest_run']} | {count_text} |"
        )
    lines.extend([
        "",
        "Rows with a recent failure keep their relations from the last complete extraction when one existed. To reproduce or resume processing, run `py -3 -u tools/extract_all_accessible.py --include-no-source --pause-seconds 5`.",
        "",
    ])
    return "\n".join(lines)


if __name__ == "__main__":
    output_path = ROOT / "docs" / "airport-data-coverage.md"
    output_path.write_text(build_report(), encoding="utf-8")
    print(f"Wrote {output_path}")

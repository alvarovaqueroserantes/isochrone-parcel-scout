"""Run integrity, relationship and geometry-structure checks on the local parcel SQLite store."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from parcel_pipeline import DB_PATH, initialize_db  # noqa: E402


THRESHOLDS = [15, 30, 45, 60]
TOLERANCE_M = 10.0


def main() -> None:
    initialize_db()
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    checks: dict[str, object] = {}
    errors: list[str] = []
    coverage_errors: list[str] = []
    coverage_warnings: list[str] = []

    source_config = json.loads((ROOT / "data" / "parcel-source-adapters.json").read_text(encoding="utf-8"))
    active_sources = [source for source in source_config.get("active_sources", [])
                      if source.get("status") == "active_local_pilot"]
    active_airports = sorted({airport_id for source in active_sources
                              for airport_id in source.get("airport_ids", [])})
    key_gated_airports = sorted({airport_id for source in source_config.get("active_sources", [])
                                 if source.get("status") == "requires_linz_api_key"
                                 for airport_id in source.get("airport_ids", [])})
    persisted_key_gated_airports = sorted(
        airport_id for airport_id in key_gated_airports
        if con.execute("SELECT 1 FROM extraction_runs WHERE airport_id=? LIMIT 1", (airport_id,)).fetchone()
    )
    active_airports = sorted(set(active_airports).union(persisted_key_gated_airports))
    checks["active_source_airports"] = active_airports
    checks["key_gated_airports"] = key_gated_airports
    checks["persisted_key_gated_airports"] = persisted_key_gated_airports

    checks["integrity_check"] = con.execute("PRAGMA integrity_check").fetchone()[0]
    if checks["integrity_check"] != "ok":
        errors.append("SQLite integrity_check did not return ok.")
    foreign_key_issues = [dict(row) for row in con.execute("PRAGMA foreign_key_check")]
    checks["foreign_key_issues"] = foreign_key_issues
    if foreign_key_issues:
        errors.append("There are broken foreign key references.")

    counts = {
        "parcels": con.execute("SELECT COUNT(*) FROM parcels").fetchone()[0],
        "parcel_rtree": con.execute("SELECT COUNT(*) FROM parcel_rtree").fetchone()[0],
        "parcel_intersections": con.execute("SELECT COUNT(*) FROM parcel_intersections").fetchone()[0],
        "isochrone_contours": con.execute("SELECT COUNT(*) FROM isochrone_contours").fetchone()[0],
        "source_keys_unique": con.execute("SELECT COUNT(*)=COUNT(DISTINCT source_id || char(0) || source_parcel_id) FROM parcels").fetchone()[0] == 1,
    }
    checks["counts"] = counts
    for label, query, message in [
        ("parcels_without_rtree", "SELECT COUNT(*) FROM parcels p LEFT JOIN parcel_rtree r USING(parcel_id) WHERE r.parcel_id IS NULL", "There are geometries without an R-tree entry."),
        ("rtree_without_parcel", "SELECT COUNT(*) FROM parcel_rtree r LEFT JOIN parcels p USING(parcel_id) WHERE p.parcel_id IS NULL", "There are R-tree entries without a parcel."),
        ("orphan_parcels", "SELECT COUNT(*) FROM parcels p LEFT JOIN parcel_intersections i USING(parcel_id) WHERE i.parcel_id IS NULL", "There are geometries without a parcel-isochrone relation."),
        ("stale_intersections", "SELECT COUNT(*) FROM parcel_intersections i WHERE NOT EXISTS (SELECT 1 FROM isochrone_contours c WHERE c.airport_id=i.airport_id AND c.threshold_minutes=i.threshold_minutes AND c.tolerance_m=i.tolerance_m AND c.geometry_hash=i.geometry_hash)", "There are intersections linked to a contour that is no longer current."),
        ("bad_parcel_areas", "SELECT COUNT(*) FROM parcels WHERE area_ha < 0", "There are negative areas."),
    ]:
        value = con.execute(query).fetchone()[0]
        checks[label] = value
        if value:
            errors.append(message)
    if counts["parcels"] != counts["parcel_rtree"]:
        errors.append("The R-tree index and the parcel table have different cardinalities.")
    if not counts["source_keys_unique"]:
        errors.append("The source/parcel identifier combination is not unique.")

    malformed_geometry_ids = []
    for row in con.execute("SELECT parcel_id,geometry_json FROM parcels"):
        try:
            geometry = json.loads(row["geometry_json"])
            coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
            geometry_type = geometry.get("type") if isinstance(geometry, dict) else None
            if geometry_type not in {"Polygon", "MultiPolygon"} or not coordinates:
                malformed_geometry_ids.append(row["parcel_id"])
        except (TypeError, json.JSONDecodeError):
            malformed_geometry_ids.append(row["parcel_id"])
    checks["malformed_geometry_count"] = len(malformed_geometry_ids)
    checks["malformed_geometry_sample_ids"] = malformed_geometry_ids[:20]
    if malformed_geometry_ids:
        errors.append("There are empty, non-polygonal, or invalid-JSON geometries.")

    active_runs = {}
    contour_sets = {}
    relation_counts = {}
    zero_hit_contours = []
    for airport_id in active_airports:
        latest_attempt = con.execute(
            "SELECT run_id,status,source_id,started_at,completed_at FROM extraction_runs WHERE airport_id=? ORDER BY run_id DESC LIMIT 1",
            (airport_id,),
        ).fetchone()
        latest_completed = con.execute(
            "SELECT run_id,status,source_id,started_at,completed_at FROM extraction_runs "
            "WHERE airport_id=? AND status='completed' ORDER BY run_id DESC LIMIT 1",
            (airport_id,),
        ).fetchone()
        active_runs[airport_id] = {
            "latest_attempt": dict(latest_attempt) if latest_attempt else None,
            "latest_completed": dict(latest_completed) if latest_completed else None,
        }
        if not latest_completed:
            coverage_errors.append(f"{airport_id} does not yet have a completed extraction.")
        elif latest_attempt and latest_attempt["status"] in {"running", "failed", "partial"}:
            coverage_warnings.append(
                f"The latest update for {airport_id} is marked as {latest_attempt['status']}; "
                "the last completed extraction is kept."
            )
        thresholds = [row[0] for row in con.execute(
            "SELECT threshold_minutes FROM isochrone_contours WHERE airport_id=? AND tolerance_m=? ORDER BY threshold_minutes",
            (airport_id, TOLERANCE_M),
        )]
        contour_sets[airport_id] = thresholds
        if thresholds != THRESHOLDS:
            coverage_errors.append(f"{airport_id} does not have the four current thresholds {THRESHOLDS}.")
        relation_counts[airport_id] = [dict(row) for row in con.execute("""
            SELECT c.threshold_minutes, COUNT(DISTINCT i.parcel_id) AS parcels
            FROM isochrone_contours c
            LEFT JOIN parcel_intersections i ON i.airport_id=c.airport_id
              AND i.threshold_minutes=c.threshold_minutes AND i.tolerance_m=c.tolerance_m
              AND i.geometry_hash=c.geometry_hash
            WHERE c.airport_id=? AND c.tolerance_m=?
            GROUP BY c.threshold_minutes ORDER BY c.threshold_minutes
        """, (airport_id, TOLERANCE_M))]
        zero_hit_contours.extend(
            {"airport_id": airport_id, "threshold_minutes": row["threshold_minutes"]}
            for row in relation_counts[airport_id] if row["parcels"] == 0
        )
    if zero_hit_contours:
        coverage_warnings.append(
            "There are contours without matches. A zero describes the query result, it does not prove that no parcels exist."
        )
    checks["latest_runs"] = active_runs
    checks["current_thresholds"] = contour_sets
    checks["current_relations_by_contour"] = relation_counts
    checks["zero_hit_contours"] = zero_hit_contours
    checks["coverage_errors"] = coverage_errors
    checks["coverage_warnings"] = coverage_warnings
    checks["passed"] = not errors and not coverage_errors
    checks["errors"] = errors
    report = {
        "schema_version": 1,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "database": str(DB_PATH),
        "active_pilot_airports": active_airports,
        "tolerance_m": TOLERANCE_M,
        **checks,
    }
    report_date = datetime.now(timezone.utc).date().isoformat()
    target = ROOT / "data" / f"parcel-db-quality-report-{report_date}.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report_path": str(target), "passed": report["passed"], "counts": counts,
                      "latest_runs": active_runs, "errors": errors}, ensure_ascii=False))
    con.close()
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

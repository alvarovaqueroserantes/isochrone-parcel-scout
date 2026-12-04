"""Sequential, restartable extraction runner for accessible parcel sources.

Successful airport runs are durable in the local SQLite database. A failed
airport is logged to stdout and does not prevent the next source from running.
The script intentionally sends one provider request stream at a time.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from parcel_pipeline import (  # noqa: E402
    DB_PATH,
    _validate_contour,
    _connect,
    active_source_for_airport,
    extract_for_airport,
    initialize_db,
    save_isochrones_only,
)


def request_json(url: str, payload: dict, timeout: int = 120, attempts: int = 4) -> dict:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    last_error = None
    for attempt in range(max(1, attempts)):
        request = Request(url, data=body, headers={
            "Content-Type": "application/json",
            "User-Agent": "AirportParcelScout/0.2 local extraction runner",
        }, method="POST")
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            last_error = RuntimeError(f"HTTP {exc.code}")
            if exc.code not in (429, 500, 502, 503, 504) or attempt + 1 >= attempts:
                raise last_error from None
        except (URLError, TimeoutError) as exc:
            last_error = RuntimeError(str(getattr(exc, "reason", exc)))
            if attempt + 1 >= attempts:
                raise last_error from None
        time.sleep(min(30.0, 1.5 * (2 ** attempt)))
    raise last_error or RuntimeError("No response was received from the service.")


def load_points() -> tuple[dict[str, dict], dict[str, dict]]:
    points = []
    for filename in ("airports.json", "projects.json"):
        points.extend(json.loads((ROOT / "data" / filename).read_text(encoding="utf-8")))
    origin_rows = json.loads((ROOT / "data" / "airport-routing-origins.json").read_text(encoding="utf-8"))
    origins = {item["airport_id"]: item for item in origin_rows.get("origins", [])}
    return ({item["id"]: item for item in points}, origins)


def already_current(airport_id: str, tolerance_m: float, minutes: list[int],
                    source_id: str, origin: dict) -> bool:
    with _connect() as con:
        rows = con.execute("""
            SELECT threshold_minutes, geometry_hash, routing_origin_json FROM isochrone_contours
            WHERE airport_id=? AND tolerance_m=? ORDER BY threshold_minutes
        """, (airport_id, tolerance_m)).fetchall()
        latest = con.execute("""
            SELECT status,source_id FROM extraction_runs WHERE airport_id=?
            ORDER BY run_id DESC LIMIT 1
        """, (airport_id,)).fetchone()
    if [int(row[0]) for row in rows] != sorted(minutes) or not latest:
        return False
    expected_origin = json.dumps(origin, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if any(json.dumps(json.loads(row[2] or "{}"), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")) != expected_origin for row in rows):
        return False
    if source_id:
        return latest[0] == "completed" and latest[1] == source_id
    return latest[0] == "no_source"


def parse_contours(response: dict, expected_minutes: list[int]) -> list[dict]:
    contours = []
    for feature in response.get("features", []):
        props = feature.get("properties") or {}
        raw = props.get("contour", props.get("time", props.get("minutes")))
        if raw is None:
            continue
        minutes = int(round(float(raw)))
        if minutes in expected_minutes and feature.get("geometry"):
            contours.append({"minutes": minutes, "geometry": feature["geometry"]})
    by_minute = {item["minutes"]: item for item in contours}
    if sorted(by_minute) != sorted(expected_minutes):
        raise RuntimeError(f"Valhalla returned thresholds {sorted(by_minute)}, expected {sorted(expected_minutes)}.")
    for contour in by_minute.values():
        _validate_contour(contour)
    return [by_minute[value] for value in sorted(by_minute)]


def main() -> int:
    parser = argparse.ArgumentParser(description="Sequentially and restartably extracts the parcels that touch each isochrone.")
    parser.add_argument("--airport", action="append", dest="airports", help="Specific ID; can be repeated.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8768", help="Local server that connects to Valhalla.")
    parser.add_argument("--minutes", nargs="+", type=int, default=[15, 30, 45, 60])
    parser.add_argument("--tolerance-m", type=float, default=10)
    parser.add_argument("--pause-seconds", type=float, default=1.0, help="Pause between airports to space out queries.")
    parser.add_argument("--include-no-source", action="store_true", help="Compute/save contours even when no parcel adapter exists.")
    parser.add_argument("--isochrones-only", action="store_true", help="Compute and save the isochrones without querying the parcel adapter.")
    parser.add_argument("--force", action="store_true", help="Recompute and extract again even when a completed run exists.")
    args = parser.parse_args()
    if args.pause_seconds < 0 or args.pause_seconds > 300:
        parser.error("--pause-seconds must be between 0 and 300.")
    initialize_db()
    points, origins = load_points()
    requested = args.airports or sorted(points)
    base_url = args.base_url.rstrip("/")
    completed = failed = skipped = 0

    for airport_id in requested:
        point = points.get(airport_id)
        origin = origins.get(airport_id)
        if not point:
            print(json.dumps({"airport_id": airport_id, "status": "unknown_airport"}))
            failed += 1
            continue
        if not origin:
            print(json.dumps({"airport_id": airport_id, "status": "missing_routing_origin"}))
            failed += 1
            continue
        if origin.get("routing_enabled") is False:
            print(json.dumps({"airport_id": airport_id, "status": "routing_disabled", "note": origin.get("notes", "")}))
            skipped += 1
            continue
        source = active_source_for_airport(airport_id)
        if args.isochrones_only:
            source_id = source.get("id", "") if source else ""
            try:
                route = request_json(base_url + "/api/isochrone", {
                    "lat": float(origin["lat"]), "lon": float(origin["lon"]), "contours": args.minutes,
                }, timeout=90)
                contours = parse_contours(route, args.minutes)
                result = save_isochrones_only(airport_id, contours, args.tolerance_m, origin)
                print(json.dumps({
                    "airport_id": airport_id,
                    "status": result["status"],
                    "run_id": result["run_id"],
                    "source_id": source_id,
                    "by_contour": result["by_contour"],
                }, ensure_ascii=True))
                completed += 1
            except Exception as exc:
                print(json.dumps({"airport_id": airport_id, "status": "failed", "error": str(exc)[:600]}, ensure_ascii=True))
                failed += 1
            if args.pause_seconds:
                time.sleep(args.pause_seconds)
            continue
        if not source and not args.include_no_source:
            print(json.dumps({"airport_id": airport_id, "status": "no_source_skipped"}))
            skipped += 1
            continue
        source_id = source.get("id", "") if source else ""
        if not args.force and already_current(airport_id, args.tolerance_m, args.minutes, source_id, origin):
            print(json.dumps({"airport_id": airport_id, "status": "already_current", "source_id": source_id}))
            skipped += 1
            continue
        try:
            route = request_json(base_url + "/api/isochrone", {
                "lat": float(origin["lat"]), "lon": float(origin["lon"]), "contours": args.minutes,
            }, timeout=90)
            contours = parse_contours(route, args.minutes)
            result = extract_for_airport(airport_id, contours, args.tolerance_m, origin)
            print(json.dumps({
                "airport_id": airport_id,
                "status": result.get("status"),
                "run_id": result.get("run_id"),
                "source_id": result.get("source_id", source_id),
                "unique_parcels": result.get("unique_parcels", 0),
                "by_contour": result.get("by_contour", []),
            }, ensure_ascii=True))
            if result.get("status") in ("completed", "no_source"):
                completed += 1
            else:
                failed += 1
        except Exception as exc:
            print(json.dumps({"airport_id": airport_id, "status": "failed", "error": str(exc)[:600]}, ensure_ascii=True))
            failed += 1
        if args.pause_seconds:
            time.sleep(args.pause_seconds)
    print(json.dumps({"summary": {"completed": completed, "failed": failed, "skipped": skipped,
                                    "database": str(DB_PATH)}}, ensure_ascii=True))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

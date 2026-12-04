"""Seed the local database from each configured local-pilot airport.

The script computes isochrones through the local server, then asks the active
country adapter for polygons intersecting only those boundary lines.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def post_json(url: str, payload: dict, timeout: int = 900) -> dict:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def load_points() -> dict[str, dict]:
    points = []
    for filename in ("airports.json", "projects.json"):
        points.extend(json.loads((ROOT / "data" / filename).read_text(encoding="utf-8")))
    origins_path = ROOT / "data" / "airport-routing-origins.json"
    origins = json.loads(origins_path.read_text(encoding="utf-8")).get("origins", [])
    origin_by_id = {origin["airport_id"]: origin for origin in origins}
    return {
        point["id"]: {**point, "routing_origin": origin_by_id.get(point["id"])}
        for point in points
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Extracts the parcels that touch the isochrones of airports with an active adapter.")
    parser.add_argument("--airport", action="append", dest="airports", help="Airport ID. Repeat the argument; defaults to all active pilots.")
    parser.add_argument("--minutes", nargs="+", type=int, default=[15, 30, 45, 60], help="Thresholds in minutes (default: 15 30 45 60).")
    parser.add_argument("--tolerance-m", type=float, default=10, help="Spatial tolerance from 0 to 100 m (default: 10).")
    parser.add_argument("--base-url", default="http://127.0.0.1:8765", help="URL of the local server.")
    parser.add_argument("--direct", action="store_true", help="Run the extraction pipeline in this process and write to the shared SQLite.")
    args = parser.parse_args()
    all_points = load_points()
    base_url = args.base_url.rstrip("/")

    with urlopen(base_url + "/api/parcel-sources", timeout=10) as response:
        sources = json.loads(response.read().decode("utf-8"))
    active_airports = {airport_id for source in sources.get("active_sources", []) for airport_id in source.get("airport_ids", [])}
    if args.direct:
        # Direct extraction runs use this process's own credentials. The local
        # routing server may have started without a key-gated adapter enabled.
        from parcel_pipeline import active_source_for_airport
        candidates = args.airports or list(all_points)
        active_airports.update(
            airport_id for airport_id in candidates
            if active_source_for_airport(airport_id) is not None
        )
    airport_ids = args.airports or sorted(active_airports)

    missing_origins = [airport_id for airport_id in airport_ids
                       if all_points.get(airport_id) and not all_points[airport_id].get("routing_origin")]
    if missing_origins:
        raise SystemExit("Missing terminal/parking access origins for: " + ", ".join(missing_origins)
                         + ". The pipeline will not use the ARP point as a silent substitute.")

    for airport_id in airport_ids:
        point = all_points.get(airport_id)
        if not point:
            raise SystemExit(f"Airport or project {airport_id} does not exist in data/airports.json or data/projects.json.")
        if airport_id not in active_airports:
            print(json.dumps({"airport_id": airport_id, "status": "no_source", "country": point.get("country")}, ensure_ascii=False))
            continue
        origin = point["routing_origin"]
        if origin.get("routing_enabled") is False:
            raise SystemExit(f"The origin for {airport_id} is not enabled for routing: {origin.get('notes', 'unvalidated access')} ")
        route = post_json(base_url + "/api/isochrone", {
            "lat": origin["lat"], "lon": origin["lon"], "contours": args.minutes
        })
        contours = []
        for feature in route.get("features", []):
            props = feature.get("properties") or {}
            value = int(round(float(props.get("contour", props.get("time", props.get("minutes"))))))
            contours.append({"minutes": value, "geometry": feature["geometry"]})
        if args.direct:
            from parcel_pipeline import extract_for_airport
            result = extract_for_airport(airport_id, contours, args.tolerance_m, origin)
        else:
            result = post_json(base_url + "/api/parcels/extract", {
                "airport_id": airport_id,
                "tolerance_m": args.tolerance_m,
                "contours": contours,
                "routing_origin": origin,
            })
        print(json.dumps({
            "airport_id": airport_id,
            "country": point.get("country"),
            "name": point.get("name"),
            "routing_origin": origin.get("name", origin.get("type", "airport reference fallback")),
            "routing_origin_confidence": origin.get("confidence", "provisional"),
            "status": result.get("status"),
            "source": result.get("source_name"),
            "run_id": result.get("run_id"),
            "by_contour": result.get("by_contour", []),
            "unique_parcels": result.get("unique_parcels"),
            "parcel_relations": result.get("parcel_relations"),
            "license_status": result.get("license_status"),
        }, ensure_ascii=True))


if __name__ == "__main__":
    main()

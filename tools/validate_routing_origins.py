"""Check configured origins against the Valhalla auto-driving graph.

This is a diagnostic only: it reports the nearest returned drivable edge and
does not change origins or isochrones. Coordinates remain editorially reviewed.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--valhalla", default="https://valhalla1.openstreetmap.de/locate")
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--max-snap-m", type=float, default=100,
                        help="Maximum snap distance to accept as a usable road-origin candidate (default: 100 m).")
    parser.add_argument("--write", action="store_true", help="Save the check to data/airport-routing-origin-validation.json.")
    args = parser.parse_args()
    origins = json.loads((ROOT / "data" / "airport-routing-origins.json").read_text(encoding="utf-8"))["origins"]
    payload = {
        "locations": [{"lat": row["lat"], "lon": row["lon"]} for row in origins],
        "costing": "auto",
        "verbose": True,
    }
    request = Request(
        args.valhalla,
        data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "AirportParcelScout/0.1 local research"},
        method="POST",
    )
    with urlopen(request, timeout=args.timeout) as response:
        correlated = json.loads(response.read().decode("utf-8"))
    if len(correlated) != len(origins):
        raise SystemExit(f"Valhalla returned {len(correlated)} results for {len(origins)} origins.")
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    checks = []
    for origin, result in zip(origins, correlated):
        edges = result.get("edges", [])
        car_edges = [edge for edge in edges if (edge.get("edge") or {}).get("access", {}).get("car") is True]
        best = min(car_edges, key=lambda edge: float(edge.get("distance", float("inf"))), default=None)
        edge = (best or {}).get("edge", {})
        edge_info = (best or {}).get("edge_info", {})
        snap = round(float(best.get("distance", 0)), 1) if best else None
        check = {
            "airport_id": origin["airport_id"],
            "confidence": origin["confidence"],
            "type": origin["type"],
            "input": {"lat": origin["lat"], "lon": origin["lon"]},
            "car_edge_found": best is not None,
            "snap_distance_m": snap,
            "correlated": {"lat": best.get("correlated_lat"), "lon": best.get("correlated_lon")} if best else None,
            "osm_way_id": edge_info.get("way_id") if best else None,
            "street_names": edge_info.get("names", []) if best else [],
            "car_access": edge.get("access", {}).get("car") if best else None,
            "access_restriction": edge.get("access_restriction") if best else None,
            "access_restrictions": edge.get("access_restrictions", []) if best else [],
            "destination_only": edge.get("destination_only") if best else None,
            "unreachable": edge.get("unreachable") if best else None,
            "edge_use": edge.get("use") if best else None,
            "routing_enabled": origin.get("routing_enabled") is not False,
            "routing_candidate_valid": bool(best is not None and snap is not None
                                             and snap <= args.max_snap_m
                                             and origin.get("routing_enabled") is not False),
        }
        checks.append(check)
    report = {
        "schema_version": 1,
        "checked_at": checked_at,
        "valhalla_endpoint": args.valhalla,
        "costing": "auto",
        "max_snap_m": args.max_snap_m,
        "attribution": "OpenStreetMap contributors, ODbL 1.0; https://www.openstreetmap.org/copyright",
        "checks": checks,
    }
    if args.write:
        target = ROOT / "data" / "airport-routing-origin-validation.json"
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Saved {target}")
    else:
        for check in checks:
            print(json.dumps(check, ensure_ascii=False))


if __name__ == "__main__":
    main()

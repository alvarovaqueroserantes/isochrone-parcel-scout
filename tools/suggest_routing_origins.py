"""Suggest car-accessible airport routing origins from nearby OSM terminal/road data.

This tool is deliberately advisory: OSM does not consistently map a passenger
curb or parking-lot gate, so every suggestion must be reviewed before being
stored as an airport's routing origin.  It prints JSON and does not modify the
airport configuration or query parcel services.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
OSM_MAP_URL = "https://api.openstreetmap.org/api/0.6/map"
OSM = "https://www.openstreetmap.org"
CAR_HIGHWAYS = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary",
    "primary_link", "secondary", "secondary_link", "tertiary",
    "tertiary_link", "unclassified", "residential", "living_street",
    "service",
}
NON_CAR_HIGHWAYS = {"footway", "path", "steps", "pedestrian", "cycleway", "bridleway", "corridor", "elevator"}


def load_airports() -> list[dict]:
    points: list[dict] = []
    for filename in ("airports.json", "projects.json"):
        points.extend(json.loads((ROOT / "data" / filename).read_text(encoding="utf-8")))
    return points


def osm_tags(element: ET.Element) -> dict[str, str]:
    return {child.attrib["k"]: child.attrib["v"] for child in element.findall("tag")}


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[1] + b[1]) / 2)
    return math.hypot((a[0] - b[0]) * 111_320 * math.cos(lat), (a[1] - b[1]) * 111_320)


def nearest_on_segment(point: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    # Local equirectangular projection is sufficient for airport-sized extents.
    lat_scale = 111_320
    lon_scale = lat_scale * math.cos(math.radians(point[1]))
    px, py = point[0] * lon_scale, point[1] * lat_scale
    ax, ay = a[0] * lon_scale, a[1] * lat_scale
    bx, by = b[0] * lon_scale, b[1] * lat_scale
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return ((ax + t * dx) / lon_scale, (ay + t * dy) / lat_scale)


def closest_point(point: tuple[float, float], line: list[tuple[float, float]]) -> tuple[tuple[float, float], float]:
    if len(line) == 1:
        return line[0], distance_m(point, line[0])
    choices = [nearest_on_segment(point, a, b) for a, b in zip(line, line[1:])]
    nearest = min(choices, key=lambda candidate: distance_m(point, candidate))
    return nearest, distance_m(point, nearest)


def fetch_map(point: dict, half_width: float, timeout: int) -> ET.Element:
    lat, lon = float(point["lat"]), float(point["lon"])
    width = half_width
    last_error: Exception | None = None
    # The OSM map endpoint limits heavily mapped bounding boxes. Retry smaller
    # extents so airports with detailed indoor mapping remain queryable.
    while width >= 0.004:
        bbox = ",".join(f"{value:.7f}" for value in (lon - width, lat - width, lon + width, lat + width))
        request = Request(
            f"{OSM_MAP_URL}?{urlencode({'bbox': bbox})}",
            headers={"User-Agent": "AirportParcelScout/0.1 (local research; contact via project README)", "Accept": "application/xml"},
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                return ET.fromstring(response.read())
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            last_error = RuntimeError(f"OSM HTTP {exc.code} at half-width {width:.4f}: {detail}")
            width /= 2
    raise last_error or RuntimeError("Could not fetch an OSM airport map extent.")


def feature_points(way: ET.Element, nodes: dict[str, tuple[float, float]]) -> list[tuple[float, float]]:
    return [nodes[nd.attrib["ref"]] for nd in way.findall("nd") if nd.attrib.get("ref") in nodes]


def suggest(point: dict, root: ET.Element) -> dict:
    nodes = {
        node.attrib["id"]: (float(node.attrib["lon"]), float(node.attrib["lat"]))
        for node in root.findall("node")
    }
    ways = root.findall("way")
    terminals: list[dict] = []
    parks: list[dict] = []
    roads: list[dict] = []
    origin = (float(point["lon"]), float(point["lat"]))
    for way in ways:
        tags = osm_tags(way)
        line = feature_points(way, nodes)
        if not line:
            continue
        center = (sum(p[0] for p in line) / len(line), sum(p[1] for p in line) / len(line))
        item = {"osm_type": "way", "osm_id": int(way.attrib["id"]), "name": tags.get("name"), "center": center, "tags": tags, "points": line}
        if tags.get("aeroway") == "terminal":
            item["distance_from_airport_m"] = round(distance_m(origin, center))
            terminals.append(item)
        if tags.get("amenity") == "parking" or tags.get("parking") in {"multi-storey", "surface"}:
            item["distance_from_airport_m"] = round(distance_m(origin, center))
            parks.append(item)
        highway = tags.get("highway")
        service = tags.get("service", "")
        if highway not in CAR_HIGHWAYS or highway in NON_CAR_HIGHWAYS:
            continue
        if tags.get("access") in {"no", "private"} or tags.get("motor_vehicle") in {"no", "private"}:
            continue
        roads.append(item)

    terminals.sort(key=lambda item: (item["distance_from_airport_m"], item["name"] or ""))
    parks.sort(key=lambda item: item["distance_from_airport_m"])
    candidates = []
    for terminal in terminals[:4]:
        terminal_point = terminal["center"]
        adjacent = []
        for road in roads:
            tags = road["tags"]
            nearest, gap = closest_point(terminal_point, road["points"])
            service = tags.get("service", "")
            # Prefer a drivable frontage near the terminal; do not let a distant
            # driveway outrank the actual adjacent road.
            penalty = 0 if service in {"driveway", "drive-through"} else 25 if service == "parking_aisle" else 0
            if tags.get("name") and any(word in tags["name"].lower() for word in ("arriv", "depart", "terminal", "airport")):
                penalty = max(0, penalty - 10)
            adjacent.append((gap + penalty, gap, road, nearest))
        adjacent.sort(key=lambda item: (item[0], item[1]))
        access_roads = []
        for _score, gap, road, nearest in [item for item in adjacent if item[1] <= 500][:3]:
            tags = road["tags"]
            access_roads.append({
                "osm_type": road["osm_type"], "osm_id": road["osm_id"],
                "name": road["name"], "highway": tags.get("highway"), "service": tags.get("service"),
                "distance_from_terminal_m": round(gap, 1),
                "nearest_point": {"lon": round(nearest[0], 7), "lat": round(nearest[1], 7)},
                "url": f"{OSM}/{road['osm_type']}/{road['osm_id']}",
            })
        candidates.append({
            "terminal": {"osm_type": terminal["osm_type"], "osm_id": terminal["osm_id"], "name": terminal["name"],
                         "center": {"lon": round(terminal_point[0], 7), "lat": round(terminal_point[1], 7)},
                         "distance_from_airport_m": terminal["distance_from_airport_m"],
                         "url": f"{OSM}/{terminal['osm_type']}/{terminal['osm_id']}"},
            "nearby_car_roads": access_roads,
        })
    return {
        "airport_id": point["id"], "name": point["name"], "status": point.get("status"),
        "existing_point": {"lat": point["lat"], "lon": point["lon"]},
        "osm_terminal_count": len(terminals), "osm_parking_count": len(parks),
        "terminal_candidates": candidates,
        "parking_candidates": [{"osm_type": park["osm_type"], "osm_id": park["osm_id"], "name": park["name"],
                                 "center": {"lon": round(park["center"][0], 7), "lat": round(park["center"][1], 7)},
                                 "distance_from_airport_m": park["distance_from_airport_m"],
                                 "url": f"{OSM}/{park['osm_type']}/{park['osm_id']}"} for park in parks[:6]],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--airport", action="append", help="Airport/project ID; repeat to limit the audit.")
    parser.add_argument("--half-width", type=float, default=0.02, help="Search half-width in degrees around each reference point (default: 0.02).")
    parser.add_argument("--timeout", type=int, default=25)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not (0.002 <= args.half_width <= 0.12):
        parser.error("--half-width must be between 0.002 and 0.12 degrees.")
    points = [point for point in load_airports() if not args.airport or point["id"] in args.airport]
    if args.airport:
        missing = sorted(set(args.airport) - {point["id"] for point in points})
        if missing:
            parser.error(f"Unknown airport/project ID(s): {', '.join(missing)}")
    for index, point in enumerate(points):
        try:
            result = suggest(point, fetch_map(point, args.half_width, args.timeout))
        except Exception as exc:  # keep the multi-airport audit useful when a request is throttled
            result = {"airport_id": point["id"], "name": point["name"], "error": str(exc)}
        print(json.dumps(result, ensure_ascii=False))
        if index + 1 < len(points):
            time.sleep(0.4)


if __name__ == "__main__":
    main()

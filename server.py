from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from pathlib import Path
import json
import os
from parcel_pipeline import (
    all_source_statuses,
    extract_for_airport,
    initialize_db,
    parcel_data_for_airport,
    parcel_summary,
)

ROOT = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", "8765"))
VALHALLA_BASE_URL = os.environ.get("VALHALLA_BASE_URL", "https://valhalla1.openstreetmap.de").rstrip("/")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def _json(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        if parsed.path == "/api/health":
            return self._json(200, {"ok": True, "valhalla": VALHALLA_BASE_URL, "parcel_store": True})
        if parsed.path == "/api/parcel-sources":
            return self._json(200, all_source_statuses())
        if parsed.path == "/api/parcel-summary":
            airport_id = query.get("airport_id", [None])[0]
            return self._json(200, parcel_summary(airport_id))
        if parsed.path == "/api/parcel-data":
            try:
                airport_id = query.get("airport_id", [""])[0]
                tolerance_m = float(query.get("tolerance_m", ["10"])[0])
                limit = int(query.get("limit", ["3000"])[0])
                bbox_arg = query.get("bbox", [None])[0]
                bbox = [float(part) for part in bbox_arg.split(",")] if bbox_arg else None
                return self._json(200, parcel_data_for_airport(airport_id, tolerance_m, bbox, limit))
            except (ValueError, TypeError) as exc:
                return self._json(400, {"error": str(exc)})
        return super().do_GET()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/isochrone", "/api/parcels/extract"):
            return self._json(404, {"error": "Route not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            max_length = 20_000_000 if path == "/api/parcels/extract" else 2_000_000
            if length <= 0 or length > max_length:
                return self._json(400, {"error": "Invalid request size"})
            body = json.loads(self.rfile.read(length))
            if path == "/api/parcels/extract":
                result = extract_for_airport(
                    str(body.get("airport_id", "")),
                    body.get("contours", []),
                    float(body.get("tolerance_m", 10)),
                    body.get("routing_origin"),
                )
                return self._json(200, result)
            lat, lon = float(body["lat"]), float(body["lon"])
            contours = [int(v) for v in body["contours"]]
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return self._json(400, {"error": "Invalid coordinates"})
            if not contours or len(contours) > 6 or any(v < 1 or v > 180 for v in contours):
                return self._json(400, {"error": "Use between one and six bands of 1 to 180 minutes"})
            colors = ["4c78a8", "36a66b", "e6a23c", "dc604d", "8e6bbd", "64748b"]
            payload = {
                "locations": [{"lat": lat, "lon": lon}],
                "costing": "auto",
                "units": "kilometers",
                "polygons": True,
                "denoise": 0.7,
                "generalize": 5,
                "contours": [{"time": value, "color": colors[i]} for i, value in enumerate(sorted(set(contours)))],
            }
            query = urlencode({"json": json.dumps(payload, separators=(",", ":"))})
            request = Request(f"{VALHALLA_BASE_URL}/isochrone?{query}", headers={
                "User-Agent": "AirportParcelScout/0.1 local research prototype",
                "X-Client-Id": "airport-parcel-scout-local-prototype",
            })
            with urlopen(request, timeout=75) as response:
                result = json.loads(response.read().decode("utf-8"))
            return self._json(200, result)
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:1200]
            return self._json(502, {"error": f"Valhalla responded HTTP {exc.code}", "detail": detail})
        except URLError as exc:
            return self._json(502, {"error": "Could not connect to Valhalla", "detail": str(exc.reason)})
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            return self._json(400, {"error": f"Invalid request: {exc}"})
        except RuntimeError as exc:
            return self._json(502, {"error": str(exc)})
        except TimeoutError:
            return self._json(504, {"error": "Valhalla took too long to respond"})


if __name__ == "__main__":
    initialize_db()
    print(f"Airport Parcel Scout: http://127.0.0.1:{PORT}")
    print(f"Valhalla: {VALHALLA_BASE_URL}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

"""Country-adapter parcel extraction and local SQLite persistence.

The first adapter family is read-only ArcGIS FeatureServer. Queries are spatially
restricted to isochrone boundary polylines; parcel interiors are never downloaded
as a catchment-wide dataset.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
import json
import math
import os
import re
import sqlite3
import tempfile
import time
from zipfile import BadZipFile, ZipFile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "airport-parcels.sqlite3"
ADAPTERS_PATH = DATA_DIR / "parcel-source-adapters.json"
USER_AGENT = "AirportParcelScout/0.2 (local read-only research prototype)"
EARTH_RADIUS_M = 6_371_008.8
MAX_RESPONSE_BYTES = 25_000_000
COUNTRYC_DATASET_ID = "d_e7395d743076a2bcc487b0d12b9bf33b"
ARCGIS_QUERY_CHUNK_VERTICES = 150
ARCGIS_DEFAULT_FEATURE_CHUNK_SIZE = 200
ARCGIS_MAX_FEATURE_CHUNK_SIZE = 1000
WFS_NS = "http://www.opengis.net/wfs/2.0"
FES_NS = "http://www.opengis.net/fes/2.0"
GML_NS = "http://www.opengis.net/gml/3.2"
_CRS_TRANSFORMERS = {}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _redact_secret_text(value: object) -> str:
    """Remove the LINZ credential from any provider error echoed to logs or SQLite."""
    message = str(value)
    api_key = os.environ.get("LINZ_API_KEY", "").strip()
    if api_key:
        message = message.replace(api_key, "[REDACTED]")
        message = message.replace(quote(api_key, safe=""), "[REDACTED]")
    return re.sub(r"(?i)(/services;key=)[^/?\s&]+", r"\1[REDACTED]", message)


def load_adapters() -> dict:
    return json.loads(ADAPTERS_PATH.read_text(encoding="utf-8"))


def active_source_for_airport(airport_id: str) -> dict | None:
    for configured in load_adapters().get("active_sources", []):
        if airport_id not in configured.get("airport_ids", []):
            continue
        if configured.get("status") == "active_local_pilot":
            return configured
        if configured.get("status") == "requires_linz_api_key":
            api_key = os.environ.get("LINZ_API_KEY", "").strip()
            if api_key:
                source = dict(configured)
                source["service_url"] = source["service_url"].replace("{LINZ_API_KEY}", quote(api_key, safe=""))
                return source
    return None


def all_source_statuses() -> dict:
    adapters = load_adapters()
    active = []
    inactive_configured = []
    for source in adapters.get("active_sources", []):
        enabled = source.get("status") == "active_local_pilot"
        if source.get("status") == "requires_linz_api_key" and os.environ.get("LINZ_API_KEY", "").strip():
            enabled = True
        public = {key: value for key, value in source.items() if key not in {"service_url", "metadata_url"}}
        if enabled:
            public["status"] = "active_local_pilot"
            active.append(public)
        else:
            inactive_configured.append(source)
    enabled_ids = {source.get("id") for source in active}
    # Prefer the current active_sources declaration over any older discovery
    # candidate with the same id (for example, a credential-gated connector).
    candidates_by_id = {source.get("id"): source for source in inactive_configured}
    for source in adapters.get("candidates_not_enabled", []):
        if source.get("id") not in enabled_ids:
            candidates_by_id.setdefault(source.get("id"), source)
    candidates = list(candidates_by_id.values())
    pending_by_airport = {}
    for source in candidates:
        for airport_id in source.get("airport_ids", []):
            pending_by_airport[airport_id] = {
                "source_id": source.get("id"),
                "dataset": source.get("dataset"),
                "country": source.get("country"),
                "status": source.get("status"),
                "reason": source.get("reason"),
                "required_action": source.get("required_action"),
                "source_url": source.get("source_url"),
            }
    return {
        "active_country_count": len({source.get("country") for source in active}),
        "active_source_count": len(active),
        "candidate_count": len(candidates),
        "countries_without_enabled_vector_adapter": adapters.get("countries_without_enabled_vector_adapter"),
        "active_sources": active,
        "candidates_not_enabled": candidates,
        "pending_by_airport": pending_by_airport,
    }


def _public_source(source: dict | None) -> dict | None:
    if not source:
        return None
    return {key: value for key, value in source.items() if key not in {"service_url", "metadata_url"}}


class _ClosingConnection(sqlite3.Connection):
    """SQLite context managers commit/rollback but do not close by default."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=120, factory=_ClosingConnection)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=120000")
    return con


def initialize_db() -> None:
    with _connect() as con:
        journal_mode = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        if journal_mode != "wal":
            con.execute("PRAGMA journal_mode=WAL")
        con.executescript("""
            CREATE TABLE IF NOT EXISTS extraction_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                airport_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                status TEXT NOT NULL,
                message TEXT,
                tolerance_m REAL NOT NULL,
                contours_json TEXT NOT NULL,
                matched_feature_count INTEGER NOT NULL DEFAULT 0,
                relation_count INTEGER NOT NULL DEFAULT 0,
                source_metadata_json TEXT NOT NULL DEFAULT '{}',
                routing_origin_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS parcels (
                parcel_id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id TEXT NOT NULL,
                source_parcel_id TEXT NOT NULL,
                source_name TEXT NOT NULL,
                properties_json TEXT NOT NULL,
                geometry_json TEXT NOT NULL,
                area_ha REAL,
                minx REAL NOT NULL,
                maxx REAL NOT NULL,
                miny REAL NOT NULL,
                maxy REAL NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                UNIQUE(source_id, source_parcel_id)
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS parcel_rtree USING rtree(
                parcel_id, minx, maxx, miny, maxy
            );
            CREATE TABLE IF NOT EXISTS isochrone_contours (
                airport_id TEXT NOT NULL,
                threshold_minutes INTEGER NOT NULL,
                tolerance_m REAL NOT NULL,
                geometry_hash TEXT NOT NULL,
                geometry_json TEXT NOT NULL,
                source_id TEXT NOT NULL,
                run_id INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                routing_origin_json TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY(airport_id, threshold_minutes, tolerance_m),
                FOREIGN KEY(run_id) REFERENCES extraction_runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS parcel_intersections (
                parcel_id INTEGER NOT NULL,
                airport_id TEXT NOT NULL,
                threshold_minutes INTEGER NOT NULL,
                tolerance_m REAL NOT NULL,
                geometry_hash TEXT NOT NULL,
                source_run_id INTEGER NOT NULL,
                matched_at TEXT NOT NULL,
                PRIMARY KEY(parcel_id, airport_id, threshold_minutes, tolerance_m, geometry_hash),
                FOREIGN KEY(parcel_id) REFERENCES parcels(parcel_id),
                FOREIGN KEY(source_run_id) REFERENCES extraction_runs(run_id)
            );
            CREATE INDEX IF NOT EXISTS idx_parcel_intersections_airport
              ON parcel_intersections(airport_id, tolerance_m, threshold_minutes, geometry_hash);
            CREATE INDEX IF NOT EXISTS idx_parcels_source
              ON parcels(source_id, source_parcel_id);
        """)
        # Additive migration for SQLite files created by earlier local pilots.
        for table in ("extraction_runs", "isochrone_contours"):
            columns = {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}
            if "routing_origin_json" not in columns:
                con.execute(f"ALTER TABLE {table} ADD COLUMN routing_origin_json TEXT NOT NULL DEFAULT '{{}}'")


def _json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _stream_geojson_features(path: Path):
    """Yield one GeoJSON feature at a time without loading the national file into RAM."""
    decoder = json.JSONDecoder()
    with path.open("r", encoding="utf-8") as stream:
        buffer = stream.read(1_048_576)
        marker = buffer.find('"features"')
        while marker < 0:
            more = stream.read(1_048_576)
            if not more:
                raise RuntimeError("The downloaded GeoJSON does not declare a features list.")
            buffer += more
            marker = buffer.find('"features"')
        cursor = buffer.find("[", marker)
        while cursor < 0:
            more = stream.read(1_048_576)
            if not more:
                raise RuntimeError("The GeoJSON ends before its features begin.")
            buffer += more
            cursor = buffer.find("[", marker)
        cursor += 1
        while True:
            while True:
                while cursor < len(buffer) and buffer[cursor] in " \t\r\n,":
                    cursor += 1
                if cursor < len(buffer) or not stream:
                    break
                more = stream.read(1_048_576)
                if not more:
                    raise RuntimeError("The GeoJSON ended before the features list closed.")
                buffer = buffer[cursor:] + more
                cursor = 0
            if cursor < len(buffer) and buffer[cursor] == "]":
                return
            try:
                feature, end = decoder.raw_decode(buffer, cursor)
            except json.JSONDecodeError:
                more = stream.read(1_048_576)
                if not more:
                    raise RuntimeError("Could not complete a GeoJSON geometry while reading the national file.")
                buffer = buffer[cursor:] + more
                cursor = 0
                continue
            cursor = end
            if isinstance(feature, dict):
                yield feature
            if cursor > 2_097_152:
                buffer = buffer[cursor:]
                cursor = 0


def _download_countryc_geojson(source: dict) -> tuple[Path, dict]:
    cache_dir = DATA_DIR / "source-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / "sla-cadastral-land-parcel.geojson"
    force = os.environ.get("AIRPORT_PARCEL_REFRESH_COUNTRYC", "").strip().lower() in {"1", "true", "yes"}
    cache_age_seconds = max(0, int(time.time() - path.stat().st_mtime)) if path.exists() else None
    if path.exists() and path.stat().st_size > 1_000_000 and not force and cache_age_seconds < 7 * 24 * 60 * 60:
        digest = sha256()
        with path.open("rb") as cached:
            for chunk in iter(lambda: cached.read(1_048_576), b""):
                digest.update(chunk)
        return path, {"cache": "reused", "file_size_bytes": path.stat().st_size,
                      "sha256": digest.hexdigest(), "cache_age_seconds": cache_age_seconds,
                      "retrieved_at": None,
                      "dataset_id": source.get("dataset_id", COUNTRYC_DATASET_ID)}

    request = Request(source["download_url"], headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=45) as response:
            manifest = json.loads(response.read(1_000_001).decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"Could not request the public SLA GeoJSON (HTTP {exc.code}).") from None
    except (URLError, TimeoutError, ValueError):
        raise RuntimeError("Could not obtain the public SLA GeoJSON URL (network failure or invalid response).") from None
    if manifest.get("code") != 0 or not manifest.get("data", {}).get("url"):
        raise RuntimeError("data.gov.sg did not return a usable GeoJSON download link.")

    temporary = path.with_suffix(".geojson.part")
    digest = sha256()
    byte_count = 0
    download_request = Request(manifest["data"]["url"], headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(download_request, timeout=180) as response, temporary.open("wb") as output:
            while True:
                chunk = response.read(1_048_576)
                if not chunk:
                    break
                byte_count += len(chunk)
                if byte_count > 2_000_000_000:
                    raise RuntimeError("The CountryC GeoJSON exceeds the local 2 GB download limit.")
                digest.update(chunk)
                output.write(chunk)
    except HTTPError as exc:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"Could not download the public SLA GeoJSON (HTTP {exc.code}).") from None
    except (URLError, TimeoutError, OSError):
        temporary.unlink(missing_ok=True)
        raise RuntimeError("Could not download the public SLA GeoJSON (network failure or local write).") from None
    if byte_count < 1_000_000:
        temporary.unlink(missing_ok=True)
        raise RuntimeError("The SLA file is incomplete or too small to be the national cadastre.")
    temporary.replace(path)
    return path, {"cache": "downloaded", "file_size_bytes": byte_count,
                  "sha256": digest.hexdigest(), "retrieved_at": utc_now(),
                  "dataset_id": source.get("dataset_id", COUNTRYC_DATASET_ID)}


def _download_geojson_zip_snapshot(source: dict) -> tuple[Path, dict]:
    """Download one named GeoJSON member from a public ZIP, with a local cache."""
    cache_dir = DATA_DIR / "source-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    filename = Path(str(source.get("cache_filename") or f"{source['id']}.geojson")).name
    path = cache_dir / filename
    force = os.environ.get("AIRPORT_PARCEL_REFRESH_SOURCE", "").strip().lower() in {"1", "true", "yes"}
    cache_age_seconds = max(0, int(time.time() - path.stat().st_mtime)) if path.exists() else None
    if path.exists() and path.stat().st_size > 10_000 and not force and cache_age_seconds < 7 * 24 * 60 * 60:
        digest = sha256()
        with path.open("rb") as cached:
            for chunk in iter(lambda: cached.read(1_048_576), b""):
                digest.update(chunk)
        return path, {"cache": "reused", "file_size_bytes": path.stat().st_size,
                      "sha256": digest.hexdigest(), "cache_age_seconds": cache_age_seconds,
                      "retrieved_at": None, "archive_member": source["archive_member"]}

    temporary_zip = cache_dir / f"{filename}.zip.part"
    temporary_geojson = path.with_suffix(path.suffix + ".part")
    digest = sha256()
    byte_count = 0
    try:
        request = Request(source["download_url"], headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=int(source.get("download_timeout_seconds", 120))) as response, temporary_zip.open("wb") as output:
            while True:
                chunk = response.read(1_048_576)
                if not chunk:
                    break
                byte_count += len(chunk)
                if byte_count > int(source.get("max_archive_bytes", 250_000_000)):
                    raise RuntimeError("The parcel ZIP exceeds the configured local download limit.")
                digest.update(chunk)
                output.write(chunk)
        expected_member = str(source["archive_member"])
        with ZipFile(temporary_zip) as archive:
            try:
                member_info = archive.getinfo(expected_member)
            except KeyError as exc:
                member_info = None
                filename_encoding = source.get("archive_filename_encoding")
                if filename_encoding:
                    for candidate in archive.infolist():
                        try:
                            recovered_name = candidate.filename.encode("cp437").decode(filename_encoding)
                        except (UnicodeEncodeError, UnicodeDecodeError):
                            recovered_name = candidate.filename
                        if recovered_name == expected_member:
                            member_info = candidate
                            break
                if member_info is None:
                    raise RuntimeError("The official ZIP no longer contains the expected GeoJSON.") from exc
            if member_info.file_size < 10_000 or member_info.file_size > int(source.get("max_geojson_bytes", 2_000_000_000)):
                raise RuntimeError("The ZIP GeoJSON is outside the size allowed by the adapter.")
            with archive.open(member_info) as member, temporary_geojson.open("wb") as output:
                extracted_bytes = 0
                while True:
                    chunk = member.read(1_048_576)
                    if not chunk:
                        break
                    extracted_bytes += len(chunk)
                    if extracted_bytes > int(source.get("max_geojson_bytes", 2_000_000_000)):
                        raise RuntimeError("The ZIP GeoJSON exceeded the configured local maximum.")
                    output.write(chunk)
        temporary_geojson.replace(path)
    except HTTPError as exc:
        raise RuntimeError(f"Could not download the official parcel ZIP (HTTP {exc.code}).") from None
    except (URLError, TimeoutError, OSError, BadZipFile):
        raise RuntimeError("Could not download or validate the official parcel ZIP.") from None
    finally:
        temporary_zip.unlink(missing_ok=True)
        temporary_geojson.unlink(missing_ok=True)
    return path, {"cache": "downloaded", "archive_size_bytes": byte_count,
                  "file_size_bytes": path.stat().st_size, "sha256": digest.hexdigest(),
                  "retrieved_at": utc_now(), "archive_member": source["archive_member"]}


def _shapefile_archive_members(archive: ZipFile, source: dict) -> dict[str, object]:
    """Find one coherent shapefile set without extracting untrusted ZIP paths."""
    prefix = str(source.get("shapefile_member_prefix", ""))
    if not prefix:
        raise RuntimeError("The shapefile source did not configure shapefile_member_prefix.")
    required = {".shp", ".shx", ".dbf", ".prj"}
    matches: dict[str, object] = {}
    for info in archive.infolist():
        name = info.filename.replace(chr(92), "/").rsplit("/", 1)[-1]
        suffix = Path(name).suffix.lower()
        if name.startswith(prefix) and suffix in required:
            if suffix in matches:
                raise RuntimeError("The ZIP contains more than one component for the same shapefile layer.")
            matches[suffix] = info
    if set(matches) != required:
        missing = ", ".join(sorted(required - set(matches)))
        raise RuntimeError(f"The official ZIP does not contain the expected shapefile set ({missing}).")
    total_uncompressed = sum(info.file_size for info in matches.values())
    if total_uncompressed > int(source.get("max_uncompressed_bytes", 2_000_000_000)):
        raise RuntimeError("The shapefile components exceed the configured local decompression limit.")
    expected_prj_text = source.get("expected_prj_contains")
    if expected_prj_text:
        prj_info = matches[".prj"]
        prj_text = archive.read(prj_info).decode("utf-8", errors="replace")
        if expected_prj_text.casefold() not in prj_text.casefold():
            raise RuntimeError("The shapefile CRS does not match the CRS expected by the adapter.")
    return matches


def _download_shapefile_zip_snapshot(source: dict) -> tuple[Path, dict]:
    """Cache a public shapefile ZIP, validating its named members and CRS metadata."""
    cache_dir = DATA_DIR / "source-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    filename = Path(str(source.get("cache_filename") or f"{source['id']}.zip")).name
    path = cache_dir / filename
    force = os.environ.get("AIRPORT_PARCEL_REFRESH_SOURCE", "").strip().lower() in {"1", "true", "yes"}
    cache_age_seconds = max(0, int(time.time() - path.stat().st_mtime)) if path.exists() else None

    def digest_file(file_path: Path) -> str:
        digest = sha256()
        with file_path.open("rb") as cached:
            for chunk in iter(lambda: cached.read(1_048_576), b""):
                digest.update(chunk)
        return digest.hexdigest()

    if path.exists() and path.stat().st_size > 10_000 and not force and cache_age_seconds < 7 * 24 * 60 * 60:
        try:
            with ZipFile(path) as archive:
                members = _shapefile_archive_members(archive, source)
            return path, {"cache": "reused", "archive_size_bytes": path.stat().st_size,
                          "sha256": digest_file(path), "cache_age_seconds": cache_age_seconds,
                          "retrieved_at": None,
                          "archive_members": {suffix: info.filename for suffix, info in members.items()}}
        except (BadZipFile, RuntimeError, OSError):
            path.unlink(missing_ok=True)

    temporary_zip = path.with_suffix(path.suffix + ".part")
    digest = sha256()
    byte_count = 0
    try:
        request = Request(source["download_url"], headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=int(source.get("download_timeout_seconds", 300))) as response, temporary_zip.open("wb") as output:
            while True:
                chunk = response.read(1_048_576)
                if not chunk:
                    break
                byte_count += len(chunk)
                if byte_count > int(source.get("max_archive_bytes", 500_000_000)):
                    raise RuntimeError("The parcel ZIP exceeds the configured local download limit.")
                digest.update(chunk)
                output.write(chunk)
        with ZipFile(temporary_zip) as archive:
            members = _shapefile_archive_members(archive, source)
        temporary_zip.replace(path)
    except HTTPError as exc:
        raise RuntimeError(f"Could not download the official parcel ZIP (HTTP {exc.code}).") from None
    except (URLError, TimeoutError, OSError, BadZipFile):
        raise RuntimeError("Could not download or validate the official parcel ZIP.") from None
    finally:
        temporary_zip.unlink(missing_ok=True)
    return path, {"cache": "downloaded", "archive_size_bytes": byte_count,
                  "sha256": digest.hexdigest(), "retrieved_at": utc_now(),
                  "archive_members": {suffix: info.filename for suffix, info in members.items()}}


def _transform_geojson_geometry(geometry: dict, source_crs: str, output_crs: str = "EPSG:4326") -> dict:
    """Transform nested GeoJSON coordinate arrays while preserving geometry type."""
    if source_crs.strip().upper() == output_crs.strip().upper():
        return geometry
    try:
        from pyproj import Transformer
    except ImportError as exc:
        raise RuntimeError("The source requires pyproj to transform coordinates to the WGS84 map.") from exc
    key = (source_crs, output_crs)
    transformer = _CRS_TRANSFORMERS.get(key)
    if transformer is None:
        transformer = Transformer.from_crs(source_crs, output_crs, always_xy=True)
        _CRS_TRANSFORMERS[key] = transformer

    def transform_coordinates(value):
        if (isinstance(value, (list, tuple)) and len(value) >= 2
                and isinstance(value[0], (int, float)) and isinstance(value[1], (int, float))):
            x, y = transformer.transform(float(value[0]), float(value[1]))
            if not (math.isfinite(x) and math.isfinite(y) and -180 <= x <= 180 and -90 <= y <= 90):
                raise RuntimeError("The parcel geometry transform did not produce valid EPSG:4326.")
            return [x, y, *value[2:]]
        if isinstance(value, (list, tuple)):
            return [transform_coordinates(item) for item in value]
        raise RuntimeError("The parcel geometry contains invalid GeoJSON coordinates.")

    return {**geometry, "coordinates": transform_coordinates(geometry.get("coordinates"))}


def _local_xy(point, reference_lat: float) -> tuple[float, float]:
    lon, lat = float(point[0]), float(point[1])
    if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("The CountryC GeoJSON contains coordinates that are not EPSG:4326 longitude/latitude.")
    return (EARTH_RADIUS_M * math.radians(lon) * math.cos(math.radians(reference_lat)),
            EARTH_RADIUS_M * math.radians(lat))


def _point_segment_distance_sq(point, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return (point[0] - a[0]) ** 2 + (point[1] - a[1]) ** 2
    ratio = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length_sq))
    x, y = a[0] + ratio * dx, a[1] + ratio * dy
    return (point[0] - x) ** 2 + (point[1] - y) ** 2


def _segments_within(a, b, c, d, tolerance_sq: float) -> bool:
    if (max(a[0], b[0]) + math.sqrt(tolerance_sq) < min(c[0], d[0])
            or max(c[0], d[0]) + math.sqrt(tolerance_sq) < min(a[0], b[0])
            or max(a[1], b[1]) + math.sqrt(tolerance_sq) < min(c[1], d[1])
            or max(c[1], d[1]) + math.sqrt(tolerance_sq) < min(a[1], b[1])):
        return False
    cross1 = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    cross2 = (b[0] - a[0]) * (d[1] - a[1]) - (b[1] - a[1]) * (d[0] - a[0])
    cross3 = (d[0] - c[0]) * (a[1] - c[1]) - (d[1] - c[1]) * (a[0] - c[0])
    cross4 = (d[0] - c[0]) * (b[1] - c[1]) - (d[1] - c[1]) * (b[0] - c[0])
    if ((cross1 <= 0 <= cross2 or cross2 <= 0 <= cross1)
            and (cross3 <= 0 <= cross4 or cross4 <= 0 <= cross3)):
        return True
    return min(_point_segment_distance_sq(point, start, end)
               for point, start, end in ((a, c, d), (b, c, d), (c, a, b), (d, a, b))) <= tolerance_sq


def _point_in_ring(point, ring) -> bool:
    inside = False
    if len(ring) < 4:
        return False
    x, y = point
    for a, b in zip(ring, ring[1:]):
        if ((a[1] > y) != (b[1] > y)) and x < (b[0] - a[0]) * (y - a[1]) / ((b[1] - a[1]) or 1e-30) + a[0]:
            inside = not inside
    return inside


def _point_in_polygon(point, rings) -> bool:
    return bool(rings and _point_in_ring(point, rings[0])
                and not any(_point_in_ring(point, hole) for hole in rings[1:]))


def _geometry_near_line(geometry: dict, grid: dict, reference_lat: float, tolerance_m: float) -> bool:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates") or []
    polygons = [coordinates] if geometry_type == "Polygon" else coordinates if geometry_type == "MultiPolygon" else []
    if not polygons:
        return False
    rings = [[_local_xy(point, reference_lat) for point in ring] for polygon in polygons for ring in polygon
             if isinstance(ring, list) and len(ring) >= 4]
    if not rings:
        return False
    west = min(point[0] for ring in rings for point in ring)
    east = max(point[0] for ring in rings for point in ring)
    south = min(point[1] for ring in rings for point in ring)
    north = max(point[1] for ring in rings for point in ring)
    cell_size = grid["cell_size"]
    min_cx, max_cx = math.floor((west - tolerance_m) / cell_size), math.floor((east + tolerance_m) / cell_size)
    min_cy, max_cy = math.floor((south - tolerance_m) / cell_size), math.floor((north + tolerance_m) / cell_size)
    cells = (max_cx - min_cx + 1) * (max_cy - min_cy + 1)
    if cells > 20_000:
        segment_ids = range(len(grid["segments"]))
    else:
        segment_ids = set()
        for cx in range(min_cx, max_cx + 1):
            for cy in range(min_cy, max_cy + 1):
                segment_ids.update(grid["cells"].get((cx, cy), ()))
    tolerance_sq = tolerance_m * tolerance_m
    polygon_rings = []
    polygon_index = 0
    for polygon in polygons:
        count = len(polygon)
        polygon_rings.append(rings[polygon_index:polygon_index + count])
        polygon_index += count
    for index in segment_ids:
        a, b = grid["segments"][index]
        if any(_point_in_polygon(a, polygon) or _point_in_polygon(b, polygon) for polygon in polygon_rings):
            return True
        for ring in rings:
            if any(_segments_within(a, b, edge_a, edge_b, tolerance_sq) for edge_a, edge_b in zip(ring, ring[1:])):
                return True
    return False


def _line_segment_grid(line: dict, tolerance_m: float, cell_size: float = 100.0) -> tuple[dict, float]:
    points = [point for path in (line.get("paths") or []) for point in path]
    if not points:
        raise ValueError("The WFS line does not contain vertices.")
    reference_lat = sum(float(point[1]) for point in points) / len(points)
    segments = []
    cells = {}
    for path in line.get("paths") or []:
        local = [_local_xy(point, reference_lat) for point in path]
        for a, b in zip(local, local[1:]):
            segment_id = len(segments)
            segments.append((a, b))
            min_cx = math.floor((min(a[0], b[0]) - tolerance_m) / cell_size)
            max_cx = math.floor((max(a[0], b[0]) + tolerance_m) / cell_size)
            min_cy = math.floor((min(a[1], b[1]) - tolerance_m) / cell_size)
            max_cy = math.floor((max(a[1], b[1]) + tolerance_m) / cell_size)
            for cx in range(min_cx, max_cx + 1):
                for cy in range(min_cy, max_cy + 1):
                    cells.setdefault((cx, cy), []).append(segment_id)
    return {"segments": segments, "cells": cells, "cell_size": cell_size}, reference_lat


def _arcgis_filter_features_to_line(features: list[dict], line: dict,
                                   tolerance_m: float) -> list[dict]:
    """Keep only exact isochrone-line matches from ArcGIS envelope candidates."""
    grid, reference_lat = _line_segment_grid(line, tolerance_m)
    matched = []
    for feature in features:
        geometry = _close_polygon_rings(feature.get("geometry") or {})
        if _geometry_near_line(geometry, grid, reference_lat, tolerance_m):
            matched.append({**feature, "geometry": geometry})
    return matched


def _close_polygon_rings(geometry: dict) -> dict:
    """Close valid GeoJSON polygon rings; reject malformed rings instead of losing matches."""
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    polygons = [coordinates] if geometry_type == "Polygon" else coordinates if geometry_type == "MultiPolygon" else None
    if not isinstance(polygons, list) or not polygons:
        raise RuntimeError("IDECOR returned a geometry that is not Polygon/MultiPolygon.")
    normalized = []
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            raise RuntimeError("IDECOR returned a polygon without rings.")
        rings = []
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 3:
                raise RuntimeError("IDECOR returned a parcel ring with fewer than three vertices.")
            closed = [list(point[:2]) for point in ring if isinstance(point, (list, tuple)) and len(point) >= 2]
            if len(closed) != len(ring):
                raise RuntimeError("IDECOR returned a parcel ring with invalid coordinates.")
            if closed[0] != closed[-1]:
                closed.append(closed[0][:])
            if len(closed) < 4:
                raise RuntimeError("IDECOR returned an invalid parcel ring.")
            # Validate coordinate ranges before the geometry can reach the store.
            for point in closed:
                _local_xy(point, float(point[1]))
            rings.append(closed)
        normalized.append(rings)
    result_coordinates = normalized[0] if geometry_type == "Polygon" else normalized
    return {**geometry, "coordinates": result_coordinates}


def _wfs_segment_bbox_cql(line: dict, tolerance_m: float, geometry_field: str,
                           safety_pad_m: float = 0.1) -> str:
    """Build conservative per-segment BBOX candidates for sources with invalid spatial indexes."""
    expressions = []
    pad_m = max(0.0, float(tolerance_m)) + max(0.0, float(safety_pad_m))
    for path in line.get("paths") or []:
        for start, end in zip(path, path[1:]):
            lon1, lat1 = map(float, start[:2])
            lon2, lat2 = map(float, end[:2])
            mid_lat = max(-89.9, min(89.9, max(abs(lat1), abs(lat2))))
            lat_pad = pad_m / 111_320.0
            lon_pad = pad_m / (111_320.0 * max(0.001, math.cos(math.radians(mid_lat))))
            west, east = min(lon1, lon2) - lon_pad, max(lon1, lon2) + lon_pad
            south, north = min(lat1, lat2) - lat_pad, max(lat1, lat2) + lat_pad
            expressions.append(
                f"BBOX({geometry_field},{west:.8f},{south:.8f},{east:.8f},{north:.8f},'EPSG:4326')"
            )
    if not expressions:
        raise ValueError("Could not build a BBOX query from the WFS segments.")
    return " OR ".join(expressions)


def _contour_segment_grid(geometry: dict, tolerance_m: float, cell_size: float = 100.0) -> tuple[dict, float]:
    coords = geometry.get("coordinates") or []
    polygons = [coords] if geometry.get("type") == "Polygon" else coords
    points = [point for polygon in polygons for ring in polygon for point in ring]
    if not points:
        raise ValueError("The CountryC contour has no vertices for the local intersection.")
    reference_lat = sum(float(point[1]) for point in points) / len(points)
    segments = []
    cells = {}
    for polygon in polygons:
        for ring in polygon:
            local = [_local_xy(point, reference_lat) for point in ring]
            for a, b in zip(local, local[1:]):
                segment_id = len(segments)
                segments.append((a, b))
                min_cx = math.floor((min(a[0], b[0]) - tolerance_m) / cell_size)
                max_cx = math.floor((max(a[0], b[0]) + tolerance_m) / cell_size)
                min_cy = math.floor((min(a[1], b[1]) - tolerance_m) / cell_size)
                max_cy = math.floor((max(a[1], b[1]) + tolerance_m) / cell_size)
                for cx in range(min_cx, max_cx + 1):
                    for cy in range(min_cy, max_cy + 1):
                        cells.setdefault((cx, cy), []).append(segment_id)
    return {"segments": segments, "cells": cells, "cell_size": cell_size}, reference_lat


def _arcgis_request(url: str, params: dict, timeout: int = 120,
                    attempts: int = 4, retry_base_seconds: float = 1.0,
                    request_delay_seconds: float = 0.1) -> dict:
    """Retry transient ArcGIS failures before the caller reduces its query size."""
    body = urlencode(params).encode("utf-8")
    attempts = max(1, min(6, int(attempts)))
    last_error = None
    for attempt in range(attempts):
        request = Request(url, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
            "User-Agent": USER_AGENT,
        }, method="POST")
        try:
            with urlopen(request, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("The ArcGIS service response exceeds the local limit of 25 MB.")
            result = json.loads(raw.decode("utf-8"))
            if result.get("error"):
                error = result["error"]
                code = error.get("code")
                message = f"ArcGIS {code or ''}: {error.get('message', 'query failed')}"
                if code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
                    last_error = RuntimeError(message)
                    time.sleep(min(30.0, retry_base_seconds * (2 ** attempt)))
                    continue
                raise RuntimeError(message)
            time.sleep(max(0.1, min(30.0, float(request_delay_seconds))))
            return result
        except HTTPError as exc:
            detail = exc.read(1200).decode("utf-8", "replace")
            temporary_gateway_block = (
                exc.code == 403
                and any(marker in detail.lower() for marker in (
                    "service unavailable", "temporarily unavailable", "try again later",
                ))
            )
            transient_not_found = (
                exc.code == 404
                and "the specified url cannot be found" in detail.lower()
            )
            if "<html" in detail.lower() or "<!doctype" in detail.lower():
                title = re.search(r"<title[^>]*>(.*?)</title>", detail, flags=re.IGNORECASE | re.DOTALL)
                summary = re.sub(r"\s+", " ", title.group(1)).strip() if title else "provider protection HTML"
            else:
                summary = re.sub(r"\s+", " ", detail).strip()[:240]
            last_error = RuntimeError(f"ArcGIS responded HTTP {exc.code}: {summary}")
            retryable_status = exc.code in (429, 500, 502, 503, 504) or temporary_gateway_block or transient_not_found
            if not retryable_status or attempt + 1 >= attempts:
                raise last_error from None
        except (URLError, ConnectionError) as exc:
            last_error = RuntimeError(f"Could not connect to the ArcGIS source: {getattr(exc, 'reason', exc)}")
            if attempt + 1 >= attempts:
                raise last_error from None
        except TimeoutError:
            last_error = RuntimeError("ArcGIS timed out on the query.")
            if attempt + 1 >= attempts:
                raise last_error from None
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            last_error = RuntimeError(f"ArcGIS returned an invalid JSON response: {exc}")
            if attempt + 1 >= attempts:
                raise last_error from None
        time.sleep(min(30.0, retry_base_seconds * (2 ** attempt)))
    raise last_error or RuntimeError("The ArcGIS query produced no response.")


def _arcgis_metadata(source: dict) -> dict:
    request = Request(source["metadata_url"], headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=45) as response:
            metadata = json.loads(response.read(2_000_001).decode("utf-8"))
    except (HTTPError, URLError, ValueError) as exc:
        raise RuntimeError(f"Could not verify the metadata for {source['dataset']}: {exc}") from exc
    if metadata.get("error"):
        error = metadata["error"]
        raise RuntimeError(f"ArcGIS {error.get('code', '')}: {error.get('message', 'metadata inaccessible')}")
    if metadata.get("geometryType") != "esriGeometryPolygon":
        raise RuntimeError("The configured layer no longer declares polygon geometries; extraction was stopped.")
    field_names = {field.get("name") for field in metadata.get("fields", [])}
    missing = [name for name in source["query_fields"] if name not in field_names]
    if missing:
        raise RuntimeError(f"The layer no longer contains the allowed fields: {', '.join(missing)}")
    if not metadata.get("advancedQueryCapabilities", {}).get("supportsPagination"):
        raise RuntimeError("The layer does not advertise pagination; extraction was stopped to avoid incomplete results.")
    object_id_field = metadata.get("objectIdField") or source["object_id_field"]
    if object_id_field.lower() != source["object_id_field"].lower() or object_id_field not in field_names:
        raise RuntimeError("The layer identifier field changed; review the adapter before extracting data.")
    return {
        "layer_name": metadata.get("name"),
        "max_record_count": metadata.get("maxRecordCount"),
        "object_id_field": object_id_field,
        "supports_query_distance": metadata.get("advancedQueryCapabilities", {}).get("supportsQueryWithDistance", False),
        "service_crs": metadata.get("extent", {}).get("spatialReference", {}).get("wkid", "unresolved"),
        "license_info_present": bool(metadata.get("licenseInfo")),
        "access_information_present": bool(metadata.get("accessInformation")),
        "service_editing_info": metadata.get("editingInfo", {}).get("lastEditDate"),
    }


def _arcgis_feature_chunk_size(metadata: dict, source: dict | None = None) -> int:
    """Use server-safe ID batches, with a per-source cap for heavy geometries."""
    try:
        server_limit = int(metadata.get("max_record_count"))
    except (TypeError, ValueError):
        server_limit = 0
    try:
        configured_cap = int((source or {}).get("arcgis_feature_chunk_size", ARCGIS_MAX_FEATURE_CHUNK_SIZE))
    except (TypeError, ValueError):
        configured_cap = ARCGIS_MAX_FEATURE_CHUNK_SIZE
    local_cap = max(1, min(ARCGIS_MAX_FEATURE_CHUNK_SIZE, configured_cap))
    if server_limit <= 0:
        return min(ARCGIS_DEFAULT_FEATURE_CHUNK_SIZE, local_cap)
    return min(server_limit, local_cap)


def _validate_contour(contour: dict) -> tuple[int, dict]:
    minutes = contour.get("minutes")
    geometry = contour.get("geometry")
    if not isinstance(minutes, int) or minutes < 1 or minutes > 180:
        raise ValueError("Each contour must have an integer time between 1 and 180 minutes.")
    if not isinstance(geometry, dict) or geometry.get("type") not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"The contour of {minutes} minutes is not a GeoJSON polygon.")
    if not geometry.get("coordinates"):
        raise ValueError(f"The contour of {minutes} minutes contains no coordinates.")
    return minutes, geometry


def _line_geometry(polygon: dict) -> dict:
    coords = polygon["coordinates"]
    polygons = [coords] if polygon["type"] == "Polygon" else coords
    paths = []
    for rings in polygons:
        for ring in rings:
            if not isinstance(ring, list) or len(ring) < 4:
                continue
            path = []
            for point in ring:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    continue
                lon, lat = float(point[0]), float(point[1])
                if not math.isfinite(lon) or not math.isfinite(lat) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
                    raise ValueError("The contour has coordinates outside EPSG:4326 longitude/latitude.")
                path.append([lon, lat])
            if len(path) >= 4:
                # Some routing services return GeoJSON polygon rings without
                # repeating the first vertex. Close the line before sending it
                # to spatial databases and OGC filters that require closed rings.
                if path[0] != path[-1]:
                    path.append(path[0][:])
                paths.append(path)
    if not paths:
        raise ValueError("Could not obtain a valid boundary line from the contour.")
    return {"paths": paths, "spatialReference": {"wkid": 4326}}


def _geometry_bbox(geometry: dict) -> tuple[float, float, float, float]:
    points: list[tuple[float, float]] = []
    def walk(value):
        if not isinstance(value, (list, tuple)):
            return
        if len(value) >= 2 and isinstance(value[0], (int, float)) and isinstance(value[1], (int, float)):
            lon, lat = float(value[0]), float(value[1])
            if not math.isfinite(lon) or not math.isfinite(lat) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError("ArcGIS returned coordinates that do not appear to be EPSG:4326.")
            points.append((lon, lat))
            return
        for item in value:
            walk(item)
    walk(geometry.get("coordinates"))
    if not points:
        raise ValueError("The parcel polygon contains no valid coordinates.")
    xs, ys = zip(*points)
    return min(xs), max(xs), min(ys), max(ys)


def _ring_area_m2(ring: list) -> float:
    if len(ring) < 4:
        return 0.0
    total = 0.0
    for current, following in zip(ring, ring[1:]):
        lon1, lat1 = map(math.radians, current[:2])
        lon2, lat2 = map(math.radians, following[:2])
        total += (lon2 - lon1) * (2.0 + math.sin(lat1) + math.sin(lat2))
    return abs(total * EARTH_RADIUS_M * EARTH_RADIUS_M / 2.0)


def _signed_ring_area(ring: list) -> float:
    return sum(current[0] * following[1] - following[0] * current[1]
               for current, following in zip(ring, ring[1:])) / 2.0


def _point_in_ring(point: list, ring: list) -> bool:
    x, y = point[:2]
    inside = False
    for current, following in zip(ring, ring[1:]):
        x1, y1 = current[:2]
        x2, y2 = following[:2]
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
    return inside


def _arcgis_polygon_to_geojson(geometry: dict, fallback_spatial_reference: dict | None = None) -> dict:
    rings = geometry.get("rings") if isinstance(geometry, dict) else None
    if not isinstance(rings, list) or not rings:
        raise RuntimeError("ArcGIS returned a polygon without rings.")
    spatial_reference = geometry.get("spatialReference") or fallback_spatial_reference or {}
    wkid = spatial_reference.get("latestWkid") or spatial_reference.get("wkid")
    normalized: list[list[list[float]]] = []
    for ring in rings:
        if not isinstance(ring, list) or len(ring) < 4:
            continue
        points = []
        for point in ring:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                continue
            lon, lat = float(point[0]), float(point[1])
            if not math.isfinite(lon) or not math.isfinite(lat):
                raise RuntimeError("ArcGIS returned a ring with non-finite coordinates.")
            points.append([lon, lat])
        if len(points) < 4:
            continue
        if points[0] != points[-1]:
            points.append(points[0][:])
        if any(not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90) for point in points):
            raise RuntimeError(f"ArcGIS returned coordinates outside EPSG:4326 (WKID {wkid or 'unknown'}).")
        normalized.append(points)
    if not normalized:
        raise RuntimeError("ArcGIS returned a geometry without valid rings.")

    areas = [abs(_signed_ring_area(ring)) for ring in normalized]
    parents: list[int | None] = [None] * len(normalized)
    for child_index, child in enumerate(normalized):
        containers = [index for index, candidate in enumerate(normalized)
                      if areas[index] > areas[child_index]
                      and _point_in_ring(child[0], candidate)]
        if containers:
            parents[child_index] = min(containers, key=lambda index: areas[index])

    depths: list[int] = []
    for index in range(len(normalized)):
        depth, parent = 0, parents[index]
        seen = {index}
        while parent is not None:
            if parent in seen:
                raise RuntimeError("ArcGIS returned polygon rings with cyclic hierarchy.")
            seen.add(parent)
            depth += 1
            parent = parents[parent]
        depths.append(depth)

    polygons: list[list[list[list[float]]]] = []
    shell_positions: dict[int, int] = {}
    for index, ring in enumerate(normalized):
        signed_area = _signed_ring_area(ring)
        wants_counterclockwise = depths[index] % 2 == 0
        if (signed_area > 0) != wants_counterclockwise:
            ring = list(reversed(ring))
        if depths[index] % 2 == 0:
            shell_positions[index] = len(polygons)
            polygons.append([ring])
        else:
            parent = parents[index]
            while parent is not None and depths[parent] % 2 != 0:
                parent = parents[parent]
            if parent is None or parent not in shell_positions:
                raise RuntimeError("Could not associate an interior ring with the exterior polygon.")
            polygons[shell_positions[parent]].append(ring)

    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def _arcgis_feature_to_geojson(feature: dict, fallback_spatial_reference: dict | None = None) -> dict:
    properties = feature.get("attributes") or {}
    geometry = _arcgis_polygon_to_geojson(feature.get("geometry") or {}, fallback_spatial_reference)
    return {"type": "Feature", "id": properties.get("OBJECTID") or properties.get("objectid"),
            "geometry": geometry, "properties": properties}


def _source_parcel_key(source: dict, properties: dict, feature: dict) -> str | None:
    source_field = source.get("source_id_field")
    prefixes = source.get("source_id_prefixes", {})
    composite_fields = source.get("source_key_fields") or []
    if source.get("source_key_use_geometry_hash") and feature.get("id") not in (None, ""):
        # Snapshot extraction assigns this stable source key before transforming
        # coordinates. Preserve it when the normalized feature is later stored.
        return str(feature["id"])
    if composite_fields:
        values = [properties.get(field) for field in composite_fields]
        if any(value not in (None, "") for value in values):
            # Null components are meaningful in sources that omit optional
            # subdistrict fields; keep their position in the composite key.
            key_value = {"attributes": values}
            if source.get("source_key_use_geometry_hash"):
                geometry = feature.get("geometry")
                if not isinstance(geometry, dict):
                    return None
                key_value["geometry_sha256"] = sha256(_json_bytes(geometry)).hexdigest()
            return f"{source.get('source_key_prefix', '')}{_json_bytes(key_value).decode('utf-8')}"
    if source_field == "__wfs_id__":
        value = feature.get("id")
    else:
        value = properties.get(source_field)
    if value not in (None, ""):
        return f"{prefixes.get(source_field, '')}{value}"

    fallback_fields = list(source.get("fallback_id_fields") or [])
    if not fallback_fields:
        fallback_fields = [source.get("object_id_field")]
    if source.get("object_id_field") not in fallback_fields:
        fallback_fields.append(source.get("object_id_field"))
    for field in fallback_fields:
        if not field:
            continue
        value = properties.get(field)
        if value not in (None, ""):
            return f"{prefixes.get(field, '')}{value}"
    value = feature.get("id")
    return str(value) if value not in (None, "") else None


def geometry_area_ha(geometry: dict) -> float:
    polygons = [geometry.get("coordinates", [])] if geometry.get("type") == "Polygon" else geometry.get("coordinates", [])
    total = 0.0
    for rings in polygons:
        if not rings:
            continue
        total += _ring_area_m2(rings[0])
        for hole in rings[1:]:
            total -= _ring_area_m2(hole)
    return max(0.0, total / 10_000.0)


def _contour_hash(minutes: int, tolerance_m: float, geometry: dict) -> str:
    encoded = _json_bytes({"minutes": minutes, "tolerance_m": tolerance_m, "geometry": geometry})
    return sha256(encoded).hexdigest()


def _query_geometry_params(line: dict, tolerance_m: float) -> dict:
    params = {
        "where": "1=1",
        "geometry": json.dumps(line, separators=(",", ":")),
        "geometryType": "esriGeometryPolyline",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
    }
    if tolerance_m > 0:
        params["distance"] = str(tolerance_m)
        params["units"] = "esriSRUnit_Meter"
    return params


def _arcgis_query_chunk_vertices(source: dict) -> int:
    """Allow slow ArcGIS layers to use smaller boundary queries."""
    try:
        configured = int(source.get("line_query_chunk_vertices", ARCGIS_QUERY_CHUNK_VERTICES))
    except (TypeError, ValueError):
        configured = ARCGIS_QUERY_CHUNK_VERTICES
    return max(2, min(ARCGIS_QUERY_CHUNK_VERTICES, configured))


def _query_ids(source: dict, line: dict, tolerance_m: float, metadata: dict) -> list[int]:
    if tolerance_m > 0 and not metadata.get("supports_query_distance"):
        raise RuntimeError("The source does not advertise distance queries; reduce the tolerance to 0 m.")
    # ArcGIS endpoints may return HTTP 500 or silently truncate a full
    # 15–60 minute isochrone boundary with thousands of vertices. Query
    # overlapping chunks and union the IDs; each segment remains part of the
    # original boundary and parcels are still filtered only against the line.
    ids: set[int] = set()
    split_count = 0

    def query_chunk(line_chunk: dict, split_depth: int = 0) -> None:
        nonlocal split_count
        params = {"f": "json", **_query_geometry_params(line_chunk, tolerance_m), "returnIdsOnly": "true"}
        if source.get("where"):
            params["where"] = source["where"]
        try:
            response = _arcgis_request(
                source["service_url"].rstrip("/") + "/query", params,
                timeout=int(source.get("arcgis_request_timeout_seconds", 120)),
                attempts=int(source.get("arcgis_request_attempts", 4)),
                retry_base_seconds=float(source.get("arcgis_retry_base_seconds", 1)),
                request_delay_seconds=float(source.get("arcgis_min_request_interval_seconds", 0.1)),
            )
        except RuntimeError as exc:
            path = (line_chunk.get("paths") or [[]])[0]
            message = str(exc).lower()
            retryable_size_or_server_error = any(token in message for token in (
                "arcgis 500", "arcgis 502", "arcgis 503", "arcgis 504",
                "http 500", "http 502", "http 503", "http 504",
                "timed out", "timeout", "exceeds the local",
            )) or ("http 404" in message and "the specified url cannot be found" in message) or ("http 403" in message and any(token in message for token in (
                "service unavailable", "temporarily unavailable", "try again later",
            )))
            if not retryable_size_or_server_error or split_depth >= 12:
                raise
            if len(path) <= 2:
                # A few public ArcGIS layers fail even for a single line
                # segment. Query a tolerance-padded envelope as a candidate
                # superset, then locally filter fetched polygons against the
                # exact isochrone line before storing them.
                mid_lat = sum(point[1] for point in path) / len(path)
                pad_lat = tolerance_m / 111_320.0
                pad_lon = tolerance_m / max(1_113.2, 111_320.0 * math.cos(math.radians(mid_lat)))
                envelope = {
                    "xmin": min(point[0] for point in path) - pad_lon,
                    "ymin": min(point[1] for point in path) - pad_lat,
                    "xmax": max(point[0] for point in path) + pad_lon,
                    "ymax": max(point[1] for point in path) + pad_lat,
                    "spatialReference": {"wkid": 4326},
                }
                bbox_params = {
                    "f": "json",
                    "geometry": json.dumps(envelope, separators=(",", ":")),
                    "geometryType": "esriGeometryEnvelope",
                    "inSR": "4326",
                    "spatialRel": "esriSpatialRelIntersects",
                    "returnIdsOnly": "true",
                }
                if source.get("where"):
                    bbox_params["where"] = source["where"]
                response = _arcgis_request(
                    source["service_url"].rstrip("/") + "/query", bbox_params,
                    timeout=int(source.get("arcgis_request_timeout_seconds", 120)),
                    attempts=int(source.get("arcgis_request_attempts", 4)),
                    retry_base_seconds=float(source.get("arcgis_retry_base_seconds", 1)),
                    request_delay_seconds=float(source.get("arcgis_min_request_interval_seconds", 0.1)),
                )
                metadata["adaptive_envelope_fallbacks"] = (
                    int(metadata.get("adaptive_envelope_fallbacks", 0)) + 1
                )
                for value in response.get("objectIds") or []:
                    try:
                        ids.add(int(value))
                    except (TypeError, ValueError) as id_exc:
                        raise RuntimeError("The layer returned invalid object identifiers.") from id_exc
                return
            # Retry the same boundary as overlapping halves. Some public ArcGIS
            # services fail a complex polyline query even after transient retries;
            # splitting retains every original segment and avoids widening to a BBOX.
            midpoint = len(path) // 2
            spatial_reference = line_chunk.get("spatialReference", {"wkid": 4326})
            left = {"paths": [path[:midpoint + 1]], "spatialReference": spatial_reference}
            right = {"paths": [path[midpoint:]], "spatialReference": spatial_reference}
            split_count += 1
            query_chunk(left, split_depth + 1)
            query_chunk(right, split_depth + 1)
            return
        for value in response.get("objectIds") or []:
            try:
                ids.add(int(value))
            except (TypeError, ValueError) as exc:
                raise RuntimeError("The layer returned invalid object identifiers.") from exc

    for line_chunk in _chunk_line_geometry(line, _arcgis_query_chunk_vertices(source)):
        query_chunk(line_chunk)
    if split_count:
        metadata["adaptive_boundary_query_splits"] = (
            int(metadata.get("adaptive_boundary_query_splits", 0)) + split_count
        )
    return sorted(ids)


def _fetch_feature_chunk(source: dict, object_ids: list[int], metadata: dict,
                         split_depth: int = 0) -> list[dict]:
    if not object_ids:
        return []
    params = {
        "f": source.get("arcgis_feature_format", "geojson"),
        # Some ArcGIS services return IDs from a spatial query but ignore the
        # objectIds filter on the subsequent request. An explicit OID predicate
        # is reliable across both Rwanda LAIS layers and remains limited to the
        # exact IDs already returned by the boundary intersection query.
        "where": f"{metadata['object_id_field']} IN ({','.join(str(value) for value in object_ids)})",
        "outFields": ",".join(source["query_fields"]),
        "returnGeometry": "true",
        "outSR": "4326",
        "resultRecordCount": str(len(object_ids)),
    }
    try:
        result = _arcgis_request(
            source["service_url"].rstrip("/") + "/query", params,
            timeout=int(source.get("arcgis_request_timeout_seconds", 120)),
            attempts=int(source.get("arcgis_request_attempts", 4)),
            retry_base_seconds=float(source.get("arcgis_retry_base_seconds", 1)),
            request_delay_seconds=float(source.get("arcgis_min_request_interval_seconds", 0.1)),
        )
    except RuntimeError as exc:
        # Reduce geometry response size after retries; each subrequest is still
        # limited to IDs returned by the original isochrone-boundary query.
        splittable = any(marker in str(exc).lower() for marker in (
            "http 413", "http 429", "http 500", "http 502", "http 503", "http 504",
            "exceeds the local", "timed out", "could not connect",
        )) or ("http 403" in str(exc).lower() and any(marker in str(exc).lower() for marker in (
            "service unavailable", "temporarily unavailable", "try again later",
        )))
        if not splittable or len(object_ids) <= 1 or split_depth >= 16:
            raise
        midpoint = len(object_ids) // 2
        return (_fetch_feature_chunk(source, object_ids[:midpoint], metadata, split_depth + 1)
                + _fetch_feature_chunk(source, object_ids[midpoint:], metadata, split_depth + 1))
    features = result.get("features")
    if not isinstance(features, list):
        raise RuntimeError("The source did not return a GeoJSON parcel list.")
    if not features:
        raise RuntimeError("The source returned parcel IDs but did not deliver their geometries when fetching those IDs.")
    if (result.get("exceededTransferLimit") or len(features) < len(object_ids)) and len(object_ids) > 1:
        if split_depth >= 16:
            raise RuntimeError("ArcGIS kept omitting parcels after repeatedly splitting the batch.")
        midpoint = len(object_ids) // 2
        return (_fetch_feature_chunk(source, object_ids[:midpoint], metadata, split_depth + 1)
                + _fetch_feature_chunk(source, object_ids[midpoint:], metadata, split_depth + 1))
    if params["f"] == "json":
        return [_arcgis_feature_to_geojson(feature, result.get("spatialReference")) for feature in features]
    return features


def _wfs_request(source: dict, params: dict | bytes, expect_json: bool) -> dict | ET.Element:
    headers = {"User-Agent": USER_AGENT}
    if isinstance(params, bytes):
        headers["Content-Type"] = "application/xml; charset=utf-8"
        request = Request(source["service_url"], data=params, headers=headers, method="POST")
    elif source.get("request_method", "POST").upper() == "GET":
        separator = "&" if "?" in source["service_url"] else "?"
        request = Request(source["service_url"] + separator + urlencode(params), headers=headers, method="GET")
    else:
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=utf-8"
        request = Request(source["service_url"], data=urlencode(params).encode("utf-8"),
                          headers=headers, method="POST")
    attempts = max(1, int(source.get("wfs_request_attempts", 3)))
    request_timeout = max(1, int(source.get("wfs_request_timeout_seconds", 120)))
    retry_delay = max(0.0, float(source.get("wfs_retry_base_seconds", 1)))
    min_request_interval = max(0.0, float(source.get("wfs_min_request_interval_seconds", 0.1)))
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=request_timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise RuntimeError("The WFS response exceeds the local limit of 25 MB.")
        except HTTPError as exc:
            retryable_status = exc.code in (408, 429, 500, 502, 503, 504) or (
                exc.code == 400 and source.get("wfs_retry_http_400") is True) or (
                exc.code == 403 and source.get("wfs_retry_http_403") is True)
            if retryable_status and attempt + 1 < attempts:
                time.sleep(retry_delay * (2 ** attempt))
                continue
            detail = re.sub(r"\s+", " ", exc.read(1200).decode("utf-8", "replace")).strip()
            suffix = f": {detail[:360]}" if detail else ""
            raise RuntimeError(f"The WFS source responded HTTP {exc.code}{suffix}.") from None
        except (URLError, ConnectionError) as exc:
            if attempt + 1 >= attempts:
                raise RuntimeError(f"Could not connect to the WFS source after {attempts} attempts.") from None
            time.sleep(retry_delay * (2 ** attempt))
            continue
        except TimeoutError:
            if attempt + 1 >= attempts:
                raise RuntimeError(f"The WFS source timed out after {attempts} attempts.") from None
            time.sleep(retry_delay * (2 ** attempt))
            continue
        time.sleep(min_request_interval)
        try:
            if expect_json:
                result = json.loads(raw.decode("utf-8"))
                if result.get("type") != "FeatureCollection" or not isinstance(result.get("features"), list):
                    raise ValueError("unexpected feature collection")
                return result
            return ET.fromstring(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, ET.ParseError, ValueError):
            if attempt + 1 >= attempts:
                raise RuntimeError(f"The WFS source returned an empty or unexpected response after {attempts} attempts.") from None
            time.sleep(retry_delay * (2 ** attempt))
    raise RuntimeError("Could not complete the WFS request.")


def _wfs_request_error_is_retryable(error: RuntimeError) -> bool:
    """Return whether a smaller spatial request may recover a WFS failure."""
    message = str(error).lower()
    return any(marker in message for marker in (
        "http 408", "http 413", "http 429", "http 500", "http 502", "http 503", "http 504",
        "timed out", "could not connect", "exceeds the local limit",
        "empty or unexpected response",
        "wfs gml reported", "features returned but could be parsed",
    ))


def _wfs_feature_type(source: dict) -> str:
    return str(source.get("feature_type", source["dataset"]))


def _wfs_metadata(source: dict) -> dict:
    root = _wfs_request(source, {
        "service": "WFS",
        "version": "2.0.0",
        "request": "DescribeFeatureType",
        "typeNames": _wfs_feature_type(source),
    }, expect_json=False)
    if root.tag.endswith("ExceptionReport"):
        detail = " ".join(element.text or "" for element in root.iter() if element.tag.endswith("ExceptionText"))
        raise RuntimeError(f"WFS DescribeFeatureType failed: {detail or 'exception response'}")
    field_names = {element.attrib["name"] for element in root.iter()
                   if element.tag.endswith("element") and "name" in element.attrib}
    geometry_field = source.get("geometry_field", "geom")
    requested = [geometry_field, *source["query_fields"]]
    missing = [name for name in requested if name not in field_names]
    external_schema = bool(source.get("wfs_schema_xsd_include"))
    if missing and not external_schema:
        raise RuntimeError(f"WFS no longer publishes the configured fields: {', '.join(missing)}")
    return {
        "protocol": "OGC WFS 2.0",
        "feature_type": _wfs_feature_type(source),
        "geometry_field": geometry_field,
        "fields": sorted(field_names | (set(requested) if external_schema else set())),
        "field_validation": ("schema imported through XSD include; runtime feature fields are checked during extraction"
                             if external_schema else "DescribeFeatureType"),
        "source_crs": source.get("source_crs", "unknown"),
        "output_crs": source.get("output_crs", "EPSG:4326"),
        "license_info_present": False,
    }


def _wfs_cql_filter(line: dict, tolerance_m: float, geometry_field: str) -> str:
    paths = line.get("paths") or []
    if not paths:
        raise ValueError("The WFS filter contains no isochrone lines.")
    line_parts = []
    for path in paths:
        if len(path) < 2:
            continue
        line_parts.append("(" + ",".join(f"{float(lon):.8f} {float(lat):.8f}" for lon, lat in path) + ")")
    if not line_parts:
        raise ValueError("The WFS filter contains no valid line.")
    geometry_wkt = "MULTILINESTRING(" + ",".join(line_parts) + ")"
    if tolerance_m > 0:
        return f"DWITHIN({geometry_field},SRID=4326;{geometry_wkt},{tolerance_m:g},meters)"
    return f"INTERSECTS({geometry_field},SRID=4326;{geometry_wkt})"


def _wfs_fes_request(source: dict, line: dict, tolerance_m: float,
                     metadata: dict, result_type: str | None = None,
                     offset: int | None = None, count: int | None = None) -> bytes:
    """Build WFS 2.0 POST XML with an FES spatial predicate for servers that ignore CQL."""
    root_attributes = {"service": "WFS", "version": "2.0.0"}
    if result_type:
        root_attributes["resultType"] = result_type
    else:
        root_attributes["outputFormat"] = "application/json"
        if count is not None:
            root_attributes["count"] = str(int(count))
        if offset is not None:
            root_attributes["startIndex"] = str(int(offset))
    root = ET.Element(f"{{{WFS_NS}}}GetFeature", root_attributes)
    query = ET.SubElement(root, f"{{{WFS_NS}}}Query", {
        "typeNames": _wfs_feature_type(source),
        "srsName": "EPSG:4326",
    })
    fields = list(dict.fromkeys([metadata["geometry_field"], *source.get("query_fields", [])]))
    if source.get("fes_include_property_names", True):
        for field in fields:
            ET.SubElement(query, f"{{{WFS_NS}}}PropertyName").text = field

    filter_node = ET.SubElement(query, f"{{{FES_NS}}}Filter")
    spatial = ET.SubElement(filter_node, f"{{{FES_NS}}}{'DWithin' if tolerance_m > 0 else 'Intersects'}")
    ET.SubElement(spatial, f"{{{FES_NS}}}ValueReference").text = metadata["geometry_field"]
    multi_curve = ET.SubElement(spatial, f"{{{GML_NS}}}MultiCurve", {
        "srsName": "urn:ogc:def:crs:EPSG::4326",
    })
    valid_paths = [path for path in (line.get("paths") or []) if len(path) >= 2]
    if not valid_paths:
        raise ValueError("The WFS FES filter contains no valid isochrone lines.")
    for path in valid_paths:
        member = ET.SubElement(multi_curve, f"{{{GML_NS}}}curveMember")
        line_string = ET.SubElement(member, f"{{{GML_NS}}}LineString", {"srsName": "urn:ogc:def:crs:EPSG::4326"})
        pos_list = ET.SubElement(line_string, f"{{{GML_NS}}}posList", {"srsDimension": "2"})
        # GML EPSG:4326 axis order is latitude, longitude; GeoJSON/CQL remains longitude, latitude.
        pos_list.text = " ".join(
            f"{float(lat):.8f} {float(lon):.8f}" for lon, lat in path
        )
    if tolerance_m > 0:
        distance = ET.SubElement(spatial, f"{{{FES_NS}}}Distance", {
            "uom": "http://www.opengis.net/def/uom/OGC/1.0/metre",
        })
        distance.text = f"{float(tolerance_m):g}"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _chunk_line_geometry(line: dict, max_vertices: int = ARCGIS_QUERY_CHUNK_VERTICES) -> list[dict]:
    chunks = []
    for path in line.get("paths") or []:
        start = 0
        while start < len(path) - 1:
            chunk = path[start:start + max_vertices]
            if len(chunk) >= 2:
                chunks.append({"paths": [chunk], "spatialReference": line.get("spatialReference", {"wkid": 4326})})
            start += max_vertices - 1
    return chunks


def _wfs_bbox_area_m2(source: dict, bbox: list[float]) -> float:
    """Estimate a WFS BBOX area in square metres, including geographic CRSs."""
    if len(bbox) < 4:
        raise ValueError("The WFS BBOX needs four coordinates.")
    first, second, third, fourth = map(float, bbox[:4])
    axis_order = str(source.get("wfs_bbox_axis_order", "xy")).lower()
    if axis_order == "yx":
        min_lon, min_lat, max_lon, max_lat = second, first, fourth, third
    elif axis_order == "xy":
        min_lon, min_lat, max_lon, max_lat = first, second, third, fourth
    else:
        raise RuntimeError(f"Unsupported WFS axis order: {axis_order!r}.")
    try:
        from pyproj import CRS
        crs = CRS.from_user_input(source.get("wfs_bbox_crs"))
    except ImportError as exc:
        raise RuntimeError("The source requires pyproj to compute the WFS BBOX area.") from exc
    except Exception as exc:
        raise RuntimeError(f"Could not determine the WFS BBOX CRS: {exc}") from None
    width = max(0.0, max_lon - min_lon)
    height = max(0.0, max_lat - min_lat)
    if crs.is_geographic:
        center_lat = (min_lat + max_lat) / 2
        width_m = width * 111_320.0 * max(0.01, math.cos(math.radians(center_lat)))
        height_m = height * 111_320.0
        return width_m * height_m
    axes = crs.axis_info
    x_to_m = float(axes[0].unit_conversion_factor or 1.0) if axes else 1.0
    y_to_m = float(axes[1].unit_conversion_factor or 1.0) if len(axes) > 1 else x_to_m
    return width * x_to_m * height * y_to_m


def _wfs_query_line_chunks(source: dict, line: dict, tolerance_m: float,
                           metadata: dict | None = None) -> list[dict]:
    """Split projected-BBOX requests further when a provider caps query area."""
    chunks = _chunk_line_geometry(line, max(2, int(source.get(
        "line_query_chunk_vertices", ARCGIS_QUERY_CHUNK_VERTICES))))
    area_limit = float(source.get("wfs_bbox_max_area_m2", 0) or 0)
    if area_limit <= 0 or source.get("wfs_filter_mode") != "projected_bbox_local":
        return chunks
    target_crs = source.get("wfs_bbox_crs")
    try:
        from pyproj import Transformer
    except ImportError as exc:
        raise RuntimeError("The source requires pyproj to split BBOX by area.") from exc
    to_target = _CRS_TRANSFORMERS.get(("EPSG:4326", target_crs))
    if to_target is None:
        to_target = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
        _CRS_TRANSFORMERS[("EPSG:4326", target_crs)] = to_target
    to_wgs84 = _CRS_TRANSFORMERS.get((target_crs, "EPSG:4326"))
    if to_wgs84 is None:
        to_wgs84 = Transformer.from_crs(target_crs, "EPSG:4326", always_xy=True)
        _CRS_TRANSFORMERS[(target_crs, "EPSG:4326")] = to_wgs84

    result: list[dict] = []
    split_count = 0
    def divide(path: list[list[float]], depth: int = 0) -> None:
        nonlocal split_count
        chunk = {"paths": [path], "spatialReference": line.get("spatialReference", {"wkid": 4326})}
        bbox = [float(value) for value in _wfs_projected_bbox(source, chunk, tolerance_m).split(",")[:4]]
        if _wfs_bbox_area_m2(source, bbox) <= area_limit:
            result.append(chunk)
            return
        if depth >= 32:
            raise RuntimeError("Could not reduce the WFS BBOX to the configured area limit.")
        if len(path) > 2:
            midpoint = len(path) // 2
            left, right = path[:midpoint + 1], path[midpoint:]
        else:
            x1, y1 = to_target.transform(float(path[0][0]), float(path[0][1]))
            x2, y2 = to_target.transform(float(path[1][0]), float(path[1][1]))
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            mlon, mlat = to_wgs84.transform(mx, my)
            middle = [float(mlon), float(mlat)]
            if middle == path[0] or middle == path[1]:
                raise RuntimeError("Could not subdivide the WFS BBOX further without losing precision.")
            left, right = [path[0], middle], [middle, path[1]]
        split_count += 1
        divide(left, depth + 1)
        divide(right, depth + 1)

    for chunk in chunks:
        divide(chunk["paths"][0])
    if metadata is not None and split_count:
        metadata["bbox_area_adaptive_splits"] = (
            int(metadata.get("bbox_area_adaptive_splits", 0)) + split_count
        )
        metadata["bbox_area_limit_m2"] = area_limit
    return result


def _split_wfs_line_chunk(source: dict, line: dict) -> list[dict]:
    """Bisect one local query line when a provider's per-BBOX feature cap is hit."""
    paths = [path for path in (line.get("paths") or []) if len(path) >= 2]
    if len(paths) != 1:
        raise ValueError("Adaptive WFS subdivision needs a single line per fragment.")
    path = paths[0]
    if len(path) > 2:
        midpoint_index = len(path) // 2
        left, right = path[:midpoint_index + 1], path[midpoint_index:]
    else:
        target_crs = source.get("wfs_bbox_crs")
        if not target_crs:
            raise RuntimeError("WFS density subdivision requires a configured projected CRS.")
        try:
            from pyproj import Transformer
        except ImportError as exc:
            raise RuntimeError("WFS density subdivision requires pyproj.") from exc
        to_target = _CRS_TRANSFORMERS.get(("EPSG:4326", target_crs))
        if to_target is None:
            to_target = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
            _CRS_TRANSFORMERS[("EPSG:4326", target_crs)] = to_target
        to_wgs84 = _CRS_TRANSFORMERS.get((target_crs, "EPSG:4326"))
        if to_wgs84 is None:
            to_wgs84 = Transformer.from_crs(target_crs, "EPSG:4326", always_xy=True)
            _CRS_TRANSFORMERS[(target_crs, "EPSG:4326")] = to_wgs84
        x1, y1 = to_target.transform(float(path[0][0]), float(path[0][1]))
        x2, y2 = to_target.transform(float(path[1][0]), float(path[1][1]))
        middle_x, middle_y = (x1 + x2) / 2, (y1 + y2) / 2
        middle_lon, middle_lat = to_wgs84.transform(middle_x, middle_y)
        middle = [float(middle_lon), float(middle_lat)]
        if middle == path[0] or middle == path[1]:
            raise RuntimeError("WFS subdivision reached the coordinate precision limit.")
        left, right = [path[0], middle], [middle, path[1]]
    spatial_reference = line.get("spatialReference", {"wkid": 4326})
    return [
        {"paths": [left], "spatialReference": spatial_reference},
        {"paths": [right], "spatialReference": spatial_reference},
    ]


def _expand_wfs_line_chunk(source: dict, line: dict, tolerance_m: float,
                           metadata: dict | None = None) -> list[dict]:
    """Spatially bisect a query line and reapply provider BBOX-area limits.

    A sub-segment that is degenerate after projection cannot be bisected further;
    it covers no area, so it is dropped instead of aborting the whole run.
    """
    try:
        pieces = _split_wfs_line_chunk(source, line)
    except RuntimeError as exc:
        if "precisi" in str(exc).lower():
            return []
        raise
    expanded = []
    for segment in pieces:
        expanded.extend(_wfs_query_line_chunks(source, segment, tolerance_m, metadata))
    if not expanded:
        return []
    if len(expanded) < 2:
        raise RuntimeError("WFS spatial subdivision did not produce smaller fragments.")
    return expanded


def _wfs_matched_count(source: dict, cql_filter: str | None, line: dict | None = None,
                       tolerance_m: float = 0, metadata: dict | None = None) -> int | None:
    # Some MapServer WFS deployments return numberMatched="unknown" even for
    # resultType=hits. Those sources must opt into safe next-link pagination.
    if source.get("wfs_total_unknown"):
        return None
    filter_mode = source.get("wfs_filter_mode")
    if filter_mode == "projected_bbox_local":
        if line is None:
            raise ValueError("The WFS projected-BBOX query requires line geometry.")
        request_payload = {
            "service": "WFS", "version": "2.0.0", "request": "GetFeature",
            "typeNames": _wfs_feature_type(source), "resultType": "hits",
            "srsName": source.get("wfs_bbox_srs", source.get("wfs_bbox_crs")),
            "bbox": _wfs_projected_bbox(source, line, tolerance_m),
        }
    elif filter_mode == "fes_xml":
        if line is None or metadata is None:
            raise ValueError("The WFS FES query requires line geometry and metadata.")
        request_payload = _wfs_fes_request(source, line, tolerance_m, metadata, result_type="hits")
    else:
        request_payload = {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": _wfs_feature_type(source),
            "resultType": "hits",
            "cql_filter": cql_filter,
        }
    root = _wfs_request(source, request_payload, expect_json=False)
    if root.tag.endswith("ExceptionReport"):
        detail = " ".join(element.text or "" for element in root.iter() if element.tag.endswith("ExceptionText"))
        raise RuntimeError(f"WFS spatial query failed: {detail or 'exception response'}")
    value = root.attrib.get("numberMatched") or root.attrib.get("numberOfFeatures")
    try:
        count = int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("WFS did not report the number of matching parcels.") from exc
    if count > 250_000:
        raise RuntimeError("The WFS query exceeded the local 250,000-match limit; stopped without downloading the full area.")
    return count


def _wfs_feature_page(source: dict, cql_filter: str | None, offset: int, count: int,
                      metadata: dict, line: dict | None = None,
                      tolerance_m: float = 0) -> dict:
    fields = [metadata["geometry_field"], *source["query_fields"]]
    filter_mode = source.get("wfs_filter_mode")
    if filter_mode == "projected_bbox_local":
        if line is None:
            raise ValueError("The WFS projected-BBOX download requires line geometry.")
        request_payload = {
            "service": "WFS", "version": "2.0.0", "request": "GetFeature",
            "typeNames": _wfs_feature_type(source),
            "srsName": source.get("wfs_response_crs", "EPSG:4326"),
            "bbox": _wfs_projected_bbox(source, line, tolerance_m),
            "count": count, "startIndex": offset,
        }
        if not source.get("wfs_omit_output_format"):
            request_payload["outputFormat"] = source.get("wfs_output_format", "application/json")
        if not source.get("wfs_omit_property_name"):
            request_payload["propertyName"] = ",".join(fields)
        validation_attempts = max(1, min(5, int(source.get("wfs_feature_validation_attempts", 1))))
        retry_delay = max(0.0, min(30.0, float(source.get("wfs_validation_retry_base_seconds", 1.0))))
        for attempt in range(validation_attempts):
            raw_page = _wfs_request(source, request_payload,
                                    expect_json=source.get("wfs_response_mode") != "gml")
            try:
                page = (_wfs_gml_feature_collection(source, raw_page)
                        if source.get("wfs_response_mode") == "gml" else raw_page)
                return _wfs_finalize_feature_page(source, page)
            except RuntimeError as exc:
                # A few public WFS servers intermittently misreport numberReturned
                # or clip a GML member. Re-fetch the same spatial page before
                # surfacing the count mismatch; never publish the shorter page.
                retryable_validation = "WFS GML reported" in str(exc) and "features returned but could be parsed" in str(exc)
                if not retryable_validation or attempt + 1 >= validation_attempts:
                    raise
                time.sleep(min(30.0, retry_delay * (attempt + 1)))
        raise RuntimeError("The WFS page exhausted its GML validation retries.")
    if filter_mode == "fes_xml":
        if line is None:
            raise ValueError("The WFS FES download requires line geometry.")
        request_payload = _wfs_fes_request(source, line, tolerance_m, metadata,
                                           offset=offset, count=count)
    else:
        request_payload = {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": _wfs_feature_type(source),
            "outputFormat": "application/json",
            "srsName": "EPSG:4326",
            "propertyName": ",".join(fields),
            "count": count,
            "startIndex": offset,
            "cql_filter": cql_filter,
        }
    adaptive_min = int(source.get("adaptive_page_split_min_size", 0))
    if adaptive_min <= 0:
        return _wfs_finalize_feature_page(
            source, _wfs_request(source, request_payload, expect_json=True))
    adaptive_min = max(1, adaptive_min)
    try:
        page = _wfs_request(source, request_payload, expect_json=True)
    except RuntimeError as exc:
        retryable = any(marker in str(exc) for marker in (
            "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504",
            "exceeds the local", "timed out", "unexpected format", "empty response",
            "empty or unexpected response",
        ))
        if not retryable or count <= adaptive_min:
            raise
        page = None

    if page is not None and len(page["features"]) == count:
        return _wfs_finalize_feature_page(source, page)
    if count <= adaptive_min:
        return _wfs_finalize_feature_page(source, page) if page is not None else page

    # IGN may time out or clip large GetFeature pages even though the spatial
    # hit count is valid. Retry the same requested range as smaller offset pages.
    first_count = count // 2
    second_count = count - first_count
    first = _wfs_feature_page(source, cql_filter, offset, first_count, metadata, line, tolerance_m)
    second = _wfs_feature_page(source, cql_filter, offset + first_count, second_count,
                               metadata, line, tolerance_m)
    first_total = first.get("totalFeatures")
    second_total = second.get("totalFeatures")
    if first_total is not None and second_total is not None and first_total != second_total:
        raise RuntimeError("WFS returned different counts when splitting an adaptive page.")
    return _wfs_finalize_feature_page(source, {
        "type": "FeatureCollection",
        "totalFeatures": first_total if first_total is not None else second_total,
        "features": first["features"] + second["features"],
    })


def _wfs_projected_bbox(source: dict, line: dict, tolerance_m: float) -> str:
    """Make a tight native-CRS BBOX around one short WGS84 line chunk."""
    target_crs = source.get("wfs_bbox_crs")
    if not target_crs:
        raise RuntimeError("The WFS source did not configure wfs_bbox_crs for projected_bbox_local mode.")
    try:
        from pyproj import Transformer
    except ImportError as exc:
        raise RuntimeError("The source requires pyproj; install the project dependencies with pip install -r requirements.txt.") from exc
    transformer = _CRS_TRANSFORMERS.get(("EPSG:4326", target_crs))
    if transformer is None:
        transformer = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
        _CRS_TRANSFORMERS[("EPSG:4326", target_crs)] = transformer
    projected = []
    for path in line.get("paths") or []:
        for lon, lat in path:
            x, y = transformer.transform(float(lon), float(lat))
            if not (math.isfinite(x) and math.isfinite(y)):
                raise RuntimeError("Could not project a WFS line coordinate.")
            projected.append((x, y))
    if not projected:
        raise ValueError("The WFS line contains no projectable coordinates.")
    pad_x = pad_y = max(0.0, float(tolerance_m))
    is_geographic = False
    try:
        from pyproj import CRS
        is_geographic = CRS.from_user_input(target_crs).is_geographic
        if is_geographic:
            lat = sum(float(point[1]) for path in (line.get("paths") or []) for point in path) / max(
                1, sum(len(path) for path in (line.get("paths") or [])))
            pad_y = pad_x = 0.0
            pad_y = float(tolerance_m) / 111_320.0
            pad_x = float(tolerance_m) / max(1.0, 111_320.0 * math.cos(math.radians(lat)))
    except Exception as exc:
        raise RuntimeError(f"Could not determine the WFS CRS unit {target_crs}: {exc}") from None
    minx = min(point[0] for point in projected) - pad_x
    miny = min(point[1] for point in projected) - pad_y
    maxx = max(point[0] for point in projected) + pad_x
    maxy = max(point[1] for point in projected) + pad_y
    axis_order = str(source.get("wfs_bbox_axis_order", "xy")).lower()
    if axis_order == "yx":
        minx, miny, maxx, maxy = miny, minx, maxy, maxx
    elif axis_order != "xy":
        raise RuntimeError(f"Unsupported WFS axis order: {axis_order!r}.")
    precision = 8 if is_geographic else 3
    return (f"{minx:.{precision}f},{miny:.{precision}f},"
            f"{maxx:.{precision}f},{maxy:.{precision}f},{target_crs}")


def _gml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _gml_ring_coordinates(ring: ET.Element, axis_order: str = "xy") -> list[list[float]]:
    coordinates: list[list[float]] = []
    pos_list = next((element for element in ring.iter()
                     if _gml_local_name(element.tag) == "posList"), None)
    if pos_list is not None:
        values = (pos_list.text or "").split()
        dimension = int(pos_list.attrib.get("srsDimension", "2"))
        if dimension < 2 or len(values) % dimension:
            raise RuntimeError("GML returned an invalid ring coordinate list.")
        for index in range(0, len(values), dimension):
            coordinate = [float(values[index]), float(values[index + 1])]
            coordinates.append(coordinate[::-1] if axis_order == "yx" else coordinate)
    else:
        for element in ring.iter():
            if _gml_local_name(element.tag) == "pos":
                values = (element.text or "").split()
                if len(values) < 2:
                    raise RuntimeError("GML returned an invalid ring coordinate.")
                coordinate = [float(values[0]), float(values[1])]
                coordinates.append(coordinate[::-1] if axis_order == "yx" else coordinate)
    if len(coordinates) < 4:
        raise RuntimeError("GML returned an incomplete polygon ring.")
    if coordinates[0] != coordinates[-1]:
        coordinates.append(coordinates[0][:])
    return coordinates


def _gml_polygon_coordinates(polygon: ET.Element, axis_order: str = "xy") -> list[list[list[float]]]:
    rings = []
    for boundary in polygon:
        kind = _gml_local_name(boundary.tag)
        if kind not in ("exterior", "interior"):
            continue
        ring = next((element for element in boundary.iter()
                     if _gml_local_name(element.tag) == "LinearRing"), None)
        if ring is None:
            raise RuntimeError("GML returned a polygon boundary without a LinearRing.")
        rings.append(_gml_ring_coordinates(ring, axis_order))
    if not rings:
        raise RuntimeError("GML returned a polygon without rings.")
    return rings


def _wfs_gml_feature_collection(source: dict, root: ET.Element) -> dict:
    """Convert the limited GML 3.2 surface subset used by cadastral WFS to GeoJSON."""
    if _gml_local_name(root.tag) == "ExceptionReport":
        detail = " ".join(element.text or "" for element in root.iter()
                          if _gml_local_name(element.tag) == "ExceptionText")
        raise RuntimeError(f"WFS GML query failed: {detail or 'exception response'}")
    features = []
    geometry_field = source.get("geometry_field", "geom")
    axis_order = str(source.get("wfs_gml_axis_order", "xy")).lower()
    if axis_order not in ("xy", "yx"):
        raise RuntimeError(f"Unsupported GML axis order: {axis_order!r}.")
    gml_id_name = "{http://www.opengis.net/gml/3.2}id"
    for member in root.iter():
        if _gml_local_name(member.tag) not in ("member", "featureMember"):
            continue
        feature_node = next((child for child in member
                             if _gml_local_name(child.tag) not in ("boundedBy",)), None)
        if feature_node is None:
            continue
        properties = {}
        geometry_node = None
        for child in feature_node:
            field_name = _gml_local_name(child.tag)
            if field_name == geometry_field:
                geometry_node = child
            elif field_name != "boundedBy":
                value = "".join(child.itertext()).strip()
                properties[field_name] = value if value else None
        polygon_nodes = []
        if geometry_node is not None:
            polygon_nodes = [element for element in geometry_node.iter()
                             if _gml_local_name(element.tag) in ("Polygon", "PolygonPatch")]
        if not polygon_nodes:
            raise RuntimeError("WFS GML returned a parcel without polygon geometry.")
        source_id_field = source.get("source_id_field")
        if source_id_field and source_id_field != "__wfs_id__":
            if not str(properties.get(source_id_field) or "").strip():
                raise RuntimeError(f"WFS GML returned a parcel without identifier {source_id_field}.")
        polygons = [_gml_polygon_coordinates(element, axis_order) for element in polygon_nodes]
        geometry = ({"type": "Polygon", "coordinates": polygons[0]}
                    if len(polygons) == 1 else
                    {"type": "MultiPolygon", "coordinates": polygons})
        features.append({
            "type": "Feature",
            "id": feature_node.attrib.get(gml_id_name),
            "properties": properties,
            "geometry": geometry,
        })
    returned = root.attrib.get("numberReturned")
    if returned and returned.isdigit() and int(returned) != len(features):
        provider_reports_empty_page = (
            int(returned) == 0 and bool(features)
            and source.get("wfs_allow_zero_returned_with_features") is True
        )
        if not provider_reports_empty_page:
            raise RuntimeError(
                f"WFS GML reported {returned} features returned but could be parsed {len(features)}; extraction stopped."
            )
    return {
        "type": "FeatureCollection",
        "totalFeatures": root.attrib.get("numberMatched", "unknown"),
        "features": features,
        "serverReturnedCount": returned,
        "hasMore": bool(root.attrib.get("next")),
    }


def _wfs_reproject_features(source: dict, page: dict) -> dict:
    source_crs = source.get("wfs_response_crs", "EPSG:4326")
    if str(source_crs).upper() in ("EPSG:4326", "CRS:84", "OGC:CRS84"):
        return page
    try:
        from pyproj import Transformer
    except ImportError as exc:
        raise RuntimeError("The WFS response requires pyproj to reproject to EPSG:4326.") from exc
    transformer = _CRS_TRANSFORMERS.get((source_crs, "EPSG:4326"))
    if transformer is None:
        transformer = Transformer.from_crs(source_crs, "EPSG:4326", always_xy=True)
        _CRS_TRANSFORMERS[(source_crs, "EPSG:4326")] = transformer

    def convert(value):
        if (isinstance(value, list) and len(value) >= 2
                and isinstance(value[0], (int, float)) and isinstance(value[1], (int, float))):
            lon, lat = transformer.transform(float(value[0]), float(value[1]))
            return [lon, lat, *value[2:]]
        if isinstance(value, list):
            return [convert(item) for item in value]
        return value

    for feature in page.get("features", []):
        geometry = feature.get("geometry")
        if isinstance(geometry, dict) and "coordinates" in geometry:
            geometry["coordinates"] = convert(geometry["coordinates"])
    return page


def _wfs_finalize_feature_page(source: dict, page: dict) -> dict:
    page = _wfs_reproject_features(source, page)
    if source.get("wfs_only_allowlisted_properties"):
        fields = set(source.get("query_fields", []))
        source_id_field = source.get("source_id_field")
        if source_id_field and source_id_field != "__wfs_id__":
            fields.add(source_id_field)
        for feature in page.get("features", []):
            properties = feature.get("properties") or {}
            feature["properties"] = {key: properties[key] for key in fields if key in properties}
    return page


def _wfs_page_total(page: dict, matched_count: int) -> int:
    value = page.get("totalFeatures", matched_count)
    if value is None or str(value).strip().lower() in ("", "unknown"):
        # Some valid WFS servers report "unknown" for a paged GeoJSON result.
        # The preceding resultType=hits query is still the authoritative count.
        return matched_count
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("WFS returned an invalid page count.") from exc


def _wfs_unknown_count_page_state(page: dict, requested_count: int) -> str:
    if page.get("hasMore"):
        return "next"
    received_count = len(page.get("features") or [])
    if received_count and received_count >= requested_count:
        return "split"
    return "done"


def _add_unique_keys(seen: set[str], saved_keys: set[str]) -> set[str]:
    """Add a page/chunk of parcel IDs and return only IDs not seen earlier."""
    new_keys = saved_keys - seen
    seen.update(saved_keys)
    return new_keys


def _save_features(con: sqlite3.Connection, source: dict, airport_id: str, minutes: int,
                   tolerance_m: float, geometry_hash: str, run_id: int, features: list[dict]) -> tuple[int, set[str]]:
    now = utc_now()
    seen: set[str] = set()
    for feature in features:
        geometry = feature.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        properties = feature.get("properties") or {}
        parcel_key = _source_parcel_key(source, properties, feature)
        if parcel_key is None:
            continue
        bbox = _geometry_bbox(geometry)
        area_ha = geometry_area_ha(geometry)
        con.execute("""
            INSERT INTO parcels(source_id, source_parcel_id, source_name, properties_json, geometry_json,
                                area_ha, minx, maxx, miny, maxy, first_seen_at, last_seen_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id, source_parcel_id) DO UPDATE SET
              source_name=excluded.source_name,
              properties_json=excluded.properties_json,
              geometry_json=excluded.geometry_json,
              area_ha=excluded.area_ha,
              minx=excluded.minx, maxx=excluded.maxx, miny=excluded.miny, maxy=excluded.maxy,
              last_seen_at=excluded.last_seen_at
        """, (source["id"], parcel_key, source["dataset"], _json_bytes(properties).decode(),
              _json_bytes(geometry).decode(), area_ha, *bbox, now, now))
        row = con.execute("SELECT parcel_id FROM parcels WHERE source_id=? AND source_parcel_id=?", (source["id"], parcel_key)).fetchone()
        parcel_id = row[0]
        con.execute("DELETE FROM parcel_rtree WHERE parcel_id=?", (parcel_id,))
        con.execute("INSERT INTO parcel_rtree(parcel_id,minx,maxx,miny,maxy) VALUES(?,?,?,?,?)", (parcel_id, *bbox))
        con.execute("""
            INSERT OR IGNORE INTO parcel_intersections
              (parcel_id, airport_id, threshold_minutes, tolerance_m, geometry_hash, source_run_id, matched_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
        """, (parcel_id, airport_id, minutes, tolerance_m, geometry_hash, run_id, now))
        seen.add(parcel_key)
    return len(features), seen


def _activate_contours(con: sqlite3.Connection, airport_id: str, normalized: list[tuple[int, dict]],
                       tolerance_m: float, source_id: str, run_id: int, updated_at: str,
                       routing_origin_json: str = "{}",
                       matched_by_contour: dict[int, set[str]] | None = None) -> None:
    """Atomically make a successfully extracted contour set current and prune stale relations."""
    minutes = [item[0] for item in normalized]
    for threshold, geometry in normalized:
        digest = _contour_hash(threshold, tolerance_m, geometry)
        con.execute("""
            INSERT INTO isochrone_contours(airport_id,threshold_minutes,tolerance_m,geometry_hash,geometry_json,source_id,run_id,updated_at,routing_origin_json)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(airport_id,threshold_minutes,tolerance_m) DO UPDATE SET
              geometry_hash=excluded.geometry_hash, geometry_json=excluded.geometry_json,
              source_id=excluded.source_id, run_id=excluded.run_id, updated_at=excluded.updated_at,
              routing_origin_json=excluded.routing_origin_json
        """, (airport_id, threshold, tolerance_m, digest, _json_bytes(geometry).decode(), source_id, run_id,
              updated_at, routing_origin_json))

    marks = ",".join("?" for _ in minutes)
    con.execute(f"""
        DELETE FROM isochrone_contours
        WHERE airport_id=? AND tolerance_m=? AND threshold_minutes NOT IN ({marks})
    """, [airport_id, tolerance_m, *minutes])
    con.execute("""
        DELETE FROM parcel_intersections
        WHERE airport_id=? AND tolerance_m=?
          AND NOT EXISTS (
            SELECT 1 FROM isochrone_contours c
            WHERE c.airport_id=parcel_intersections.airport_id
              AND c.threshold_minutes=parcel_intersections.threshold_minutes
              AND c.tolerance_m=parcel_intersections.tolerance_m
              AND c.geometry_hash=parcel_intersections.geometry_hash
          )
    """, (airport_id, tolerance_m))

    # A successful refresh with unchanged contour hashes can still return a
    # different parcel set (for example, after a source layer is corrected).
    # Mark the current run's matched source IDs, carry forward provenance for
    # rows that still match, then remove all older matches for the same contour.
    con.execute("""
        CREATE TEMP TABLE IF NOT EXISTS active_run_matches (
            parcel_id INTEGER NOT NULL,
            threshold_minutes INTEGER NOT NULL,
            geometry_hash TEXT NOT NULL,
            PRIMARY KEY(parcel_id, threshold_minutes, geometry_hash)
        ) WITHOUT ROWID
    """)
    con.execute("DELETE FROM active_run_matches")
    for threshold, geometry in normalized:
        keys = sorted((matched_by_contour or {}).get(threshold, set()))
        if not keys:
            continue
        digest = _contour_hash(threshold, tolerance_m, geometry)
        for offset in range(0, len(keys), 500):
            key_chunk = keys[offset:offset + 500]
            marks = ",".join("?" for _ in key_chunk)
            rows = con.execute(
                f"SELECT parcel_id FROM parcels WHERE source_id=? AND source_parcel_id IN ({marks})",
                [source_id, *key_chunk],
            )
            con.executemany(
                "INSERT OR IGNORE INTO active_run_matches(parcel_id,threshold_minutes,geometry_hash) VALUES(?,?,?)",
                [(row[0], threshold, digest) for row in rows],
            )
    con.execute("""
        UPDATE parcel_intersections
        SET source_run_id=?, matched_at=?
        WHERE airport_id=? AND tolerance_m=?
          AND EXISTS (
            SELECT 1 FROM active_run_matches m
            WHERE m.parcel_id=parcel_intersections.parcel_id
              AND m.threshold_minutes=parcel_intersections.threshold_minutes
              AND m.geometry_hash=parcel_intersections.geometry_hash
          )
    """, (run_id, updated_at, airport_id, tolerance_m))
    con.execute("""
        DELETE FROM parcel_intersections
        WHERE airport_id=? AND tolerance_m=? AND source_run_id<>?
          AND EXISTS (
            SELECT 1 FROM isochrone_contours c
            WHERE c.airport_id=parcel_intersections.airport_id
              AND c.threshold_minutes=parcel_intersections.threshold_minutes
              AND c.tolerance_m=parcel_intersections.tolerance_m
              AND c.geometry_hash=parcel_intersections.geometry_hash
          )
    """, (airport_id, tolerance_m, run_id))
    _delete_orphan_parcels(con)


def _activate_contours_without_parcels(con: sqlite3.Connection, airport_id: str,
                                       normalized: list[tuple[int, dict]], tolerance_m: float,
                                       run_id: int, updated_at: str,
                                       routing_origin_json: str = "{}") -> None:
    """Persist valid route results without pretending that parcels were queried.

    Keep existing parcel relations whose contour geometry is unchanged. If a
    route changes, remove only relations tied to the superseded geometry.
    """
    minutes = [item[0] for item in normalized]
    for threshold, geometry in normalized:
        digest = _contour_hash(threshold, tolerance_m, geometry)
        con.execute("""
            INSERT INTO isochrone_contours(airport_id,threshold_minutes,tolerance_m,geometry_hash,
              geometry_json,source_id,run_id,updated_at,routing_origin_json)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(airport_id,threshold_minutes,tolerance_m) DO UPDATE SET
              geometry_hash=excluded.geometry_hash, geometry_json=excluded.geometry_json,
              source_id='', run_id=excluded.run_id, updated_at=excluded.updated_at,
              routing_origin_json=excluded.routing_origin_json
        """, (airport_id, threshold, tolerance_m, digest, _json_bytes(geometry).decode(), "", run_id,
              updated_at, routing_origin_json))
    marks = ",".join("?" for _ in minutes)
    con.execute(f"""
        DELETE FROM isochrone_contours
        WHERE airport_id=? AND tolerance_m=? AND threshold_minutes NOT IN ({marks})
    """, [airport_id, tolerance_m, *minutes])
    con.execute(f"""
        DELETE FROM parcel_intersections
        WHERE airport_id=? AND tolerance_m=?
          AND (threshold_minutes NOT IN ({marks}) OR NOT EXISTS (
            SELECT 1 FROM isochrone_contours c
            WHERE c.airport_id=parcel_intersections.airport_id
              AND c.threshold_minutes=parcel_intersections.threshold_minutes
              AND c.tolerance_m=parcel_intersections.tolerance_m
              AND c.geometry_hash=parcel_intersections.geometry_hash
          ))
    """, [airport_id, tolerance_m, *minutes])
    _delete_orphan_parcels(con)


def _delete_orphan_parcels(con: sqlite3.Connection) -> None:
    """Keep only stored geometries that still belong to a live airport-contour relation."""
    con.execute("DELETE FROM parcel_rtree WHERE parcel_id NOT IN (SELECT DISTINCT parcel_id FROM parcel_intersections)")
    con.execute("DELETE FROM parcels WHERE parcel_id NOT IN (SELECT DISTINCT parcel_id FROM parcel_intersections)")


def _supersede_running_runs(con: sqlite3.Connection, airport_id: str) -> None:
    """Close orphaned 'running' runs for one airport before starting a new one.

    A single airport must never carry two concurrent extractions. A new run is
    authoritative, so matches left by a previously interrupted run are removed
    instead of staying visible against the unchanged contour geometry.
    """
    run_ids = [row[0] for row in con.execute(
        "SELECT run_id FROM extraction_runs WHERE airport_id=? AND status='running'", (airport_id,))]
    if not run_ids:
        return
    marks = ",".join("?" for _ in run_ids)
    con.execute(f"DELETE FROM parcel_intersections WHERE source_run_id IN ({marks})", run_ids)
    con.execute(f"UPDATE extraction_runs SET status='interrupted', completed_at=?, message=? "
                f"WHERE run_id IN ({marks})",
                [utc_now(), "Previous run interrupted; superseded by a new run.", *run_ids])
    _delete_orphan_parcels(con)


def _rollback_failed_extraction(con: sqlite3.Connection, run_id: int, message: str,
                                metadata: dict, completed_at: str) -> None:
    """Remove unpublished matches and mark a failed refresh without partial counts."""
    con.execute("DELETE FROM parcel_intersections WHERE source_run_id=?", (run_id,))
    _delete_orphan_parcels(con)
    con.execute("""
        UPDATE extraction_runs SET status='failed', completed_at=?, message=?,
          matched_feature_count=0, relation_count=0, source_metadata_json=? WHERE run_id=?
    """, (completed_at, message, _json_bytes(metadata).decode(), run_id))


def _extract_geojson_snapshot(source: dict, airport_id: str, normalized: list[tuple[int, dict]],
                              tolerance_m: float, run_id: int, downloader,
                              source_crs: str = "EPSG:4326") -> tuple[dict, list[dict], set[str], int, dict[int, set[str]]]:
    path, download_metadata = downloader(source)
    contour_indexes = {}
    for minutes, geometry in normalized:
        contour_indexes[minutes] = (_contour_hash(minutes, tolerance_m, geometry),
                                    *_contour_segment_grid(geometry, tolerance_m))
    seen_by_contour = {minutes: set() for minutes, _geometry in normalized}
    total_seen: set[str] = set()
    relations = 0
    feature_count = 0
    pending_by_contour = {minutes: [] for minutes, _geometry in normalized}
    pending_count = 0
    batch_size = 200
    keep_cache = os.environ.get("AIRPORT_PARCEL_KEEP_SOURCE_CACHE", "").strip().lower() in {"1", "true", "yes"}

    def flush_pending() -> None:
        nonlocal relations, pending_count
        if not pending_count:
            return
        with _connect() as con:
            for minutes, features in pending_by_contour.items():
                if not features:
                    continue
                digest = contour_indexes[minutes][0]
                _count, saved_keys = _save_features(con, source, airport_id, minutes, tolerance_m,
                                                     digest, run_id, features)
                new_keys = saved_keys - seen_by_contour[minutes]
                relations += len(new_keys)
                seen_by_contour[minutes].update(saved_keys)
                total_seen.update(saved_keys)
                features.clear()
        pending_count = 0

    try:
        for feature in _stream_geojson_features(path):
            feature_count += 1
            geometry = feature.get("geometry")
            if not isinstance(geometry, dict) or geometry.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            geometry = _transform_geojson_geometry(geometry, source_crs, "EPSG:4326")
            properties = feature.get("properties") or {}
            parcel_key = _source_parcel_key(source, properties, feature)
            if parcel_key is None:
                continue
            compact_feature = {
                "type": "Feature",
                "id": parcel_key,
                "geometry": geometry,
                "properties": {key: properties[key] for key in source["query_fields"] if key in properties},
            }
            for minutes, _contour_geometry in normalized:
                _digest, grid, reference_lat = contour_indexes[minutes]
                if _geometry_near_line(geometry, grid, reference_lat, tolerance_m):
                    pending_by_contour[minutes].append(compact_feature)
                    pending_count += 1
            if pending_count >= batch_size:
                flush_pending()
        flush_pending()
    finally:
        if not keep_cache:
            path.unlink(missing_ok=True)
    if not feature_count:
        raise RuntimeError("The GeoJSON file contains no parcel features.")
    by_contour = [{"minutes": minutes, "matched_parcels": len(seen_by_contour[minutes])}
                  for minutes, _geometry in normalized]
    metadata = {**download_metadata, "feature_count_scanned": feature_count,
                "matching_method": "streamed GeoJSON plus local metre-projected line/polygon distance",
                "source_crs": source_crs, "output_crs": "EPSG:4326",
                "tolerance_m": tolerance_m,
                "source_cache_retained": keep_cache}
    return metadata, by_contour, total_seen, relations, seen_by_contour


def _extract_countryc_snapshot(source: dict, airport_id: str, normalized: list[tuple[int, dict]],
                                tolerance_m: float, run_id: int) -> tuple[dict, list[dict], set[str], int, dict[int, set[str]]]:
    return _extract_geojson_snapshot(source, airport_id, normalized, tolerance_m, run_id,
                                     _download_countryc_geojson, "EPSG:4326")


def _extract_geojson_zip_snapshot(source: dict, airport_id: str, normalized: list[tuple[int, dict]],
                                  tolerance_m: float, run_id: int) -> tuple[dict, list[dict], set[str], int, dict[int, set[str]]]:
    return _extract_geojson_snapshot(source, airport_id, normalized, tolerance_m, run_id,
                                     _download_geojson_zip_snapshot, source.get("source_crs", "EPSG:4326"))


def _extract_shapefile_zip_snapshot(source: dict, airport_id: str, normalized: list[tuple[int, dict]],
                                    tolerance_m: float, run_id: int) -> tuple[dict, list[dict], set[str], int, dict[int, set[str]]]:
    """Stream a regional shapefile, spatially prefilter by contour bbox, then test exact line proximity."""
    try:
        import shapefile
        from pyproj import Transformer
    except ImportError as exc:
        raise RuntimeError("The shapefile source requires pyshp and pyproj; install requirements.txt.") from exc

    path, download_metadata = _download_shapefile_zip_snapshot(source)
    source_crs = source.get("source_crs", "EPSG:4326")
    transformer_key = (source_crs, "EPSG:4326")
    transformer = _CRS_TRANSFORMERS.get(transformer_key)
    if transformer is None:
        transformer = Transformer.from_crs(source_crs, "EPSG:4326", always_xy=True)
        _CRS_TRANSFORMERS[transformer_key] = transformer
    inverse_key = ("EPSG:4326", source_crs)
    inverse_transformer = _CRS_TRANSFORMERS.get(inverse_key)
    if inverse_transformer is None:
        inverse_transformer = Transformer.from_crs("EPSG:4326", source_crs, always_xy=True)
        _CRS_TRANSFORMERS[inverse_key] = inverse_transformer

    contour_indexes = {}
    projected_envelopes: dict[int, list[tuple[float, float, float, float]]] = {}
    bbox_pad_m = max(float(tolerance_m), float(source.get("bbox_safety_pad_m", 100.0)))
    for minutes, geometry in normalized:
        line = _line_geometry(geometry)
        contour_indexes[minutes] = (_contour_hash(minutes, tolerance_m, geometry),
                                    *_contour_segment_grid(geometry, tolerance_m))
        envelopes = []
        for coordinates in line.get("paths") or []:
            projected = []
            for coordinate in coordinates:
                x, y = inverse_transformer.transform(float(coordinate[0]), float(coordinate[1]))
                if not (math.isfinite(x) and math.isfinite(y)):
                    raise RuntimeError("Could not project an isochrone coordinate to the cadastral CRS.")
                projected.append((x, y))
            if projected:
                envelopes.append((min(p[0] for p in projected) - bbox_pad_m,
                                  min(p[1] for p in projected) - bbox_pad_m,
                                  max(p[0] for p in projected) + bbox_pad_m,
                                  max(p[1] for p in projected) + bbox_pad_m))
        if not envelopes:
            raise RuntimeError("An isochrone contains no projectable coordinates for the shapefile filter.")
        projected_envelopes[minutes] = envelopes

    def bbox_matches(shape_bbox, envelopes: list[tuple[float, float, float, float]]) -> bool:
        if len(shape_bbox) < 4:
            return False
        minx, miny, maxx, maxy = map(float, shape_bbox[:4])
        return any(not (maxx < left or minx > right or maxy < bottom or miny > top)
                   for left, bottom, right, top in envelopes)

    def shape_to_geojson(shape) -> dict:
        rings = []
        part_starts = list(shape.parts) + [len(shape.points)]
        for start, end in zip(part_starts, part_starts[1:]):
            ring = []
            for x, y, *_extra in shape.points[start:end]:
                lon, lat = transformer.transform(float(x), float(y))
                if not (math.isfinite(lon) and math.isfinite(lat)
                        and -180 <= lon <= 180 and -90 <= lat <= 90):
                    raise RuntimeError("The shapefile transform produced invalid EPSG:4326 coordinates.")
                ring.append([lon, lat])
            if ring and ring[0] != ring[-1]:
                ring.append(ring[0][:])
            if len(ring) >= 4:
                rings.append(ring)
        return _arcgis_polygon_to_geojson({"rings": rings})

    seen_by_contour = {minutes: set() for minutes, _geometry in normalized}
    total_seen: set[str] = set()
    relations = 0
    feature_count = 0
    candidate_count = 0
    pending_by_contour = {minutes: [] for minutes, _geometry in normalized}
    pending_count = 0
    batch_size = 200

    def flush_pending() -> None:
        nonlocal relations, pending_count
        if not pending_count:
            return
        with _connect() as con:
            for minutes, features in pending_by_contour.items():
                if not features:
                    continue
                digest = contour_indexes[minutes][0]
                _count, saved_keys = _save_features(con, source, airport_id, minutes, tolerance_m,
                                                     digest, run_id, features)
                relations += len(saved_keys - seen_by_contour[minutes])
                seen_by_contour[minutes].update(saved_keys)
                total_seen.update(saved_keys)
                features.clear()
        pending_count = 0

    cache_dir = DATA_DIR / "source-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    with ZipFile(path) as archive:
        members = _shapefile_archive_members(archive, source)
        with tempfile.TemporaryDirectory(prefix=f"{source['id']}-", dir=cache_dir) as temporary_directory:
                temp_root = Path(temporary_directory)
                extracted: dict[str, Path] = {}
                total_written = 0
                max_uncompressed = int(source.get("max_uncompressed_bytes", 2_000_000_000))
                for suffix, info in members.items():
                    # Only the explicitly selected components are copied; ZIP paths are never joined to disk.
                    output_path = temp_root / f"source{suffix}"
                    with archive.open(info) as member, output_path.open("wb") as output:
                        while True:
                            chunk = member.read(1_048_576)
                            if not chunk:
                                break
                            total_written += len(chunk)
                            if total_written > max_uncompressed:
                                raise RuntimeError("The shapefile components exceeded the local decompression limit.")
                            output.write(chunk)
                    extracted[suffix] = output_path

                try:
                    reader = shapefile.Reader(
                        shp=str(extracted[".shp"]), shx=str(extracted[".shx"]), dbf=str(extracted[".dbf"]),
                        encoding=source.get("dbf_encoding", "utf-8"),
                    )
                except (OSError, shapefile.ShapefileException, UnicodeError) as exc:
                    raise RuntimeError(f"Could not open the parcel shapefile: {exc}") from None
                try:
                    field_names = [field[0] for field in reader.fields[1:]]
                    missing_fields = [field for field in source.get("query_fields", []) if field not in field_names]
                    if source.get("source_id_field") not in field_names or missing_fields:
                        raise RuntimeError("The shapefile no longer contains the configured allowed parcel fields.")
                    expected_count = int(reader.numRecords)
                    allowed_shape_types = {shapefile.POLYGON, getattr(shapefile, "POLYGONZ", -1),
                                            getattr(shapefile, "POLYGONM", -1)}
                    if reader.shapeType not in allowed_shape_types:
                        raise RuntimeError("The configured shapefile layer no longer contains polygons.")
                    for shape_record in reader.iterShapeRecords():
                        feature_count += 1
                        shape = shape_record.shape
                        if shape.shapeType == shapefile.NULL or not any(
                                bbox_matches(shape.bbox, projected_envelopes[m]) for m, _ in normalized):
                            continue
                        candidate_count += 1
                        geometry = shape_to_geojson(shape)
                        if geometry.get("type") not in ("Polygon", "MultiPolygon"):
                            continue
                        record = shape_record.record.as_dict()
                        properties = {key: record[key] for key in source["query_fields"] if key in record}
                        parcel_key = _source_parcel_key(source, properties, {"geometry": geometry})
                        if parcel_key is None:
                            continue
                        compact_feature = {"type": "Feature", "id": parcel_key,
                                           "geometry": geometry, "properties": properties}
                        for minutes, _contour_geometry in normalized:
                            if not bbox_matches(shape.bbox, projected_envelopes[minutes]):
                                continue
                            _digest, grid, reference_lat = contour_indexes[minutes]
                            if _geometry_near_line(geometry, grid, reference_lat, tolerance_m):
                                pending_by_contour[minutes].append(compact_feature)
                                pending_count += 1
                        if pending_count >= batch_size:
                            flush_pending()
                    if feature_count != expected_count:
                        raise RuntimeError(
                            f"The shapefile ended with {feature_count} records of {expected_count}; extraction incomplete."
                        )
                    flush_pending()
                finally:
                    reader.close()
    if not feature_count:
        raise RuntimeError("The shapefile contains no parcel records.")
    by_contour = [{"minutes": minutes, "matched_parcels": len(seen_by_contour[minutes])}
                  for minutes, _geometry in normalized]
    metadata = {**download_metadata, "feature_count_scanned": feature_count,
                "candidate_feature_count": candidate_count,
                "matching_method": "streamed shapefile records, projected contour-envelope prefilter, then local metre-projected line/polygon distance",
                "source_crs": source_crs, "output_crs": "EPSG:4326",
                "tolerance_m": tolerance_m, "bbox_safety_pad_m": bbox_pad_m,
                "source_cache_retained": True}
    return metadata, by_contour, total_seen, relations, seen_by_contour


def save_isochrones_only(airport_id: str, contours: list[dict], tolerance_m: float,
                         routing_origin: dict | None = None) -> dict:
    """Persist valid route contours without making a parcel-source claim.

    This is useful when routing succeeded but a parcel provider is unavailable.
    Existing parcel matches are retained only where their contour geometry is
    unchanged; changed contours invalidate the old spatial matches.
    """
    if not isinstance(airport_id, str) or not airport_id.strip() or len(airport_id) > 16:
        raise ValueError("Invalid airport identifier.")
    if not isinstance(tolerance_m, (int, float)) or not math.isfinite(tolerance_m) or not (0 <= tolerance_m <= 100):
        raise ValueError("Tolerance must be between 0 and 100 metres.")
    if not isinstance(contours, list) or not contours or len(contours) > 6:
        raise ValueError("Send between one and six isochrone contours.")
    normalized = [_validate_contour(item) for item in contours]
    if len({minutes for minutes, _ in normalized}) != len(normalized):
        raise ValueError("Do not repeat isochrone minutes.")

    source = active_source_for_airport(airport_id)
    source_id = source["id"] if source else ""
    started_at = utc_now()
    origin_json = _json_bytes(routing_origin or {}).decode()
    with _connect() as con:
        _supersede_running_runs(con, airport_id)
        cursor = con.execute("""
            INSERT INTO extraction_runs(airport_id,source_id,started_at,status,tolerance_m,
                                        contours_json,routing_origin_json)
            VALUES(?,?,?,?,?,?,?)
        """, (airport_id, source_id, started_at, "running", float(tolerance_m),
              json.dumps([minutes for minutes, _ in normalized]), origin_json))
        run_id = cursor.lastrowid
    try:
        completed_at = utc_now()
        with _connect() as con:
            _activate_contours_without_parcels(
                con, airport_id, normalized, float(tolerance_m), run_id, completed_at, origin_json)
            con.execute("""
                UPDATE extraction_runs SET status='isochrones_only',completed_at=?,message=?
                WHERE run_id=?
            """, (completed_at, "Isochrones saved; the parcel source was not queried.", run_id))
    except Exception as exc:
        message = _redact_secret_text(exc)
        with _connect() as con:
            con.execute("""
                UPDATE extraction_runs SET status='failed',completed_at=?,message=?
                WHERE run_id=?
            """, (utc_now(), message, run_id))
        raise RuntimeError(message) from None
    return {"status": "isochrones_only", "run_id": run_id, "airport_id": airport_id,
            "source_id": source_id, "by_contour": [
                {"minutes": minutes} for minutes, _ in normalized
            ]}


def extract_for_airport(airport_id: str, contours: list[dict], tolerance_m: float,
                        routing_origin: dict | None = None) -> dict:
    if not isinstance(airport_id, str) or not airport_id.strip() or len(airport_id) > 16:
        raise ValueError("Invalid airport identifier.")
    if not isinstance(tolerance_m, (int, float)) or not math.isfinite(tolerance_m) or not (0 <= tolerance_m <= 100):
        raise ValueError("Tolerance must be between 0 and 100 metres.")
    if not isinstance(contours, list) or not contours or len(contours) > 6:
        raise ValueError("Send between one and six isochrone contours.")
    normalized = [_validate_contour(item) for item in contours]
    if len({minutes for minutes, _ in normalized}) != len(normalized):
        raise ValueError("Do not repeat isochrone minutes.")
    source = active_source_for_airport(airport_id)
    source_id = source["id"] if source else ""
    start = utc_now()
    origin_json = _json_bytes(routing_origin or {}).decode()
    with _connect() as con:
        _supersede_running_runs(con, airport_id)
        cursor = con.execute("""
            INSERT INTO extraction_runs(airport_id,source_id,started_at,status,tolerance_m,contours_json,routing_origin_json)
            VALUES(?,?,?,?,?,?,?)
        """, (airport_id, source_id, start, "running", float(tolerance_m),
              json.dumps([m for m, _ in normalized]), origin_json))
        run_id = cursor.lastrowid
    if not source:
        with _connect() as con:
            _activate_contours_without_parcels(
                con, airport_id, normalized, float(tolerance_m), run_id, utc_now(), origin_json)
            # Keep the route status explicit; no parcel extraction is claimed.
            con.execute("UPDATE extraction_runs SET status='no_source',completed_at=?,message=? WHERE run_id=?",
                        (utc_now(), "There is no active vector adapter for this airport/country.", run_id))
        return {"status": "no_source", "run_id": run_id, "airport_id": airport_id,
                "message": "There is no active automated parcel source for this country.", "by_contour": []}

    metadata = {}
    total_seen: set[str] = set()
    relations = 0
    by_contour = []
    matched_by_contour = {minutes: set() for minutes, _geometry in normalized}
    try:
        service_type = source.get("service_type", "")
        if service_type == "Data.gov.sg national GeoJSON":
            metadata, by_contour, total_seen, relations, matched_by_contour = _extract_countryc_snapshot(
                source, airport_id, normalized, float(tolerance_m), run_id)
        elif service_type == "GeoJSON ZIP snapshot":
            metadata, by_contour, total_seen, relations, matched_by_contour = _extract_geojson_zip_snapshot(
                source, airport_id, normalized, float(tolerance_m), run_id)
        elif service_type == "Shapefile ZIP snapshot":
            metadata, by_contour, total_seen, relations, matched_by_contour = _extract_shapefile_zip_snapshot(
                source, airport_id, normalized, float(tolerance_m), run_id)
        elif service_type in ("ArcGIS FeatureServer", "ArcGIS MapServer"):
            metadata = _arcgis_metadata(source)
            metadata["boundary_query_chunk_vertices"] = _arcgis_query_chunk_vertices(source)
            metadata["feature_fetch_chunk_size"] = _arcgis_feature_chunk_size(metadata, source)
        elif service_type == "OGC WFS 2.0":
            metadata = _wfs_metadata(source)
            if source.get("wfs_filter_mode") in ("bbox_segment_local", "projected_bbox_local"):
                metadata["spatial_filter"] = "per-segment BBOX candidates, followed by local polygon-to-line distance filtering"
                metadata["bbox_safety_pad_m"] = float(tolerance_m)
                metadata["bbox_crs"] = source.get("wfs_bbox_crs", "EPSG:4326")
            if source.get("wfs_response_mode") == "gml":
                metadata["response_format"] = "GML 3.2 parsed locally"
            if source.get("wfs_total_unknown"):
                metadata["pagination"] = "WFS next-link; numberMatched is not supplied by the provider"
        else:
            raise RuntimeError(f"Unsupported vector service type: {service_type or 'no type'}")
        if service_type not in ("Data.gov.sg national GeoJSON", "GeoJSON ZIP snapshot", "Shapefile ZIP snapshot"):
            bbox_underflow_split_count = 0
            for minutes, geometry in normalized:
                digest = _contour_hash(minutes, float(tolerance_m), geometry)
                line = _line_geometry(geometry)
                if service_type in ("ArcGIS FeatureServer", "ArcGIS MapServer"):
                    envelope_fallbacks_before = int(metadata.get("adaptive_envelope_fallbacks", 0))
                    object_ids = _query_ids(source, line, float(tolerance_m), metadata)
                    local_filter_envelope_candidates = (
                        int(metadata.get("adaptive_envelope_fallbacks", 0)) > envelope_fallbacks_before
                    )
                    if len(object_ids) > 250_000:
                        raise RuntimeError("The query exceeded the local 250,000-match limit; stopped without downloading the full area.")
                    chunk_size = _arcgis_feature_chunk_size(metadata, source)
                    for offset in range(0, len(object_ids), chunk_size):
                        features = _fetch_feature_chunk(source, object_ids[offset:offset + chunk_size], metadata)
                        if local_filter_envelope_candidates:
                            features = _arcgis_filter_features_to_line(features, line, float(tolerance_m))
                        with _connect() as con:
                            _count, saved_keys = _save_features(con, source, airport_id, minutes, float(tolerance_m), digest, run_id, features)
                        relations += len(_add_unique_keys(matched_by_contour[minutes], saved_keys))
                        total_seen.update(saved_keys)
                else:
                    candidate_count = 0
                    local_bbox_candidates = 0
                    local_bbox_matches = 0
                    line_chunks = _wfs_query_line_chunks(source, line, float(tolerance_m), metadata)
                    line_chunk_index = 0
                    while line_chunk_index < len(line_chunks):
                        line_chunk = line_chunks[line_chunk_index]
                        filter_mode = source.get("wfs_filter_mode")
                        if filter_mode == "fes_xml":
                            cql_filter = None
                        elif filter_mode == "bbox_segment_local":
                            cql_filter = _wfs_segment_bbox_cql(
                                line_chunk, float(tolerance_m), metadata["geometry_field"])
                        else:
                            cql_filter = _wfs_cql_filter(
                                line_chunk, float(tolerance_m), metadata["geometry_field"])
                        try:
                            matched_count = _wfs_matched_count(
                                source, cql_filter, line_chunk, float(tolerance_m), metadata)
                        except RuntimeError as exc:
                            if (filter_mode != "projected_bbox_local"
                                    or not _wfs_request_error_is_retryable(exc)):
                                raise
                            max_splits = int(source.get("wfs_max_request_recovery_splits", 256))
                            if bbox_underflow_split_count >= max_splits:
                                raise RuntimeError(
                                    f"WFS kept failing to query the BBOX after "
                                    f"{max_splits} spatial subdivisions; extraction stopped."
                                ) from exc
                            expanded_chunks = _expand_wfs_line_chunk(
                                source, line_chunk, float(tolerance_m), metadata)
                            if len(line_chunks) - 1 + len(expanded_chunks) > 20_000:
                                raise RuntimeError(
                                    "WFS recovery would exceed 20,000 spatial fragments; "
                                    "extraction stopped to avoid uncontrolled expansion."
                                ) from exc
                            line_chunks[line_chunk_index:line_chunk_index + 1] = expanded_chunks
                            bbox_underflow_split_count += 1
                            metadata["bbox_request_recovery_splits"] = bbox_underflow_split_count
                            continue
                        per_bbox_limit = int(source.get("wfs_max_features_per_bbox", 0) or 0)
                        if matched_count is not None and per_bbox_limit and matched_count > per_bbox_limit:
                            expanded_chunks = _expand_wfs_line_chunk(
                                source, line_chunk, float(tolerance_m), metadata)
                            line_chunks[line_chunk_index:line_chunk_index + 1] = expanded_chunks
                            metadata["bbox_feature_adaptive_splits"] = (
                                int(metadata.get("bbox_feature_adaptive_splits", 0)) + 1)
                            continue
                        if matched_count is not None:
                            candidate_count += matched_count
                        if candidate_count > 500_000:
                            raise RuntimeError("WFS pages exceeded the local 500,000 accumulated-match limit; download stopped.")
                        offset = 0
                        page_size = min(10_000, max(1, int(source.get("page_size", 100))))
                        received_count = 0
                        query_feature_ids: set[str] = set()
                        local_bbox_mode = filter_mode in ("bbox_segment_local", "projected_bbox_local")
                        local_grid, local_reference_lat = (
                            _line_segment_grid(line_chunk, float(tolerance_m))
                            if local_bbox_mode else (None, None)
                        )
                        chunk_local_bbox_candidates = 0
                        chunk_local_bbox_matches = 0
                        spatial_resplit = False
                        while matched_count is None or offset < matched_count:
                            requested = (page_size if matched_count is None
                                         else min(page_size, matched_count - offset))
                            try:
                                page = _wfs_feature_page(source, cql_filter, offset, requested, metadata,
                                                         line_chunk, float(tolerance_m))
                            except RuntimeError as exc:
                                if (filter_mode != "projected_bbox_local"
                                        or not _wfs_request_error_is_retryable(exc)):
                                    raise
                                max_splits = int(source.get("wfs_max_request_recovery_splits", 256))
                                if bbox_underflow_split_count >= max_splits:
                                    raise RuntimeError(
                                        f"WFS kept failing to download a page after "
                                        f"{max_splits} spatial subdivisions; extraction stopped."
                                    ) from exc
                                expanded_chunks = _expand_wfs_line_chunk(
                                    source, line_chunk, float(tolerance_m), metadata)
                                if len(line_chunks) - 1 + len(expanded_chunks) > 20_000:
                                    raise RuntimeError(
                                        "WFS recovery would exceed 20,000 spatial fragments; "
                                        "extraction stopped to avoid uncontrolled expansion."
                                    ) from exc
                                if matched_count is None:
                                    candidate_count -= received_count
                                else:
                                    candidate_count -= matched_count
                                local_bbox_candidates -= chunk_local_bbox_candidates
                                local_bbox_matches -= chunk_local_bbox_matches
                                bbox_underflow_split_count += 1
                                metadata["bbox_request_recovery_splits"] = bbox_underflow_split_count
                                line_chunks[line_chunk_index:line_chunk_index + 1] = expanded_chunks
                                spatial_resplit = True
                                break
                            features = page["features"]
                            received_page_count = len(features)
                            page_feature_ids = {
                                key for feature in features
                                if (key := _source_parcel_key(
                                    source, feature.get("properties") or {}, feature)) is not None
                            }
                            if matched_count is not None:
                                page_total = _wfs_page_total(page, matched_count)
                                if page_total != matched_count:
                                    if filter_mode != "projected_bbox_local":
                                        raise RuntimeError(f"The WFS count changed during extraction ({matched_count} → {page_total}); re-run to avoid incomplete results.")
                                page_incomplete = (
                                    received_page_count != requested
                                    or len(page_feature_ids) != received_page_count
                                    or page_total != matched_count
                                )
                                if filter_mode == "projected_bbox_local" and page_incomplete:
                                    max_splits = int(source.get("wfs_max_bbox_underflow_splits", 256))
                                    if bbox_underflow_split_count >= max_splits:
                                        provider = source.get("provider", "WFS")
                                        raise RuntimeError(
                                            f"{provider} kept returning inconsistent pages/counts after "
                                            f"{max_splits} spatial subdivisions; extraction stopped."
                                        )
                                    expanded_chunks = _expand_wfs_line_chunk(
                                        source, line_chunk, float(tolerance_m), metadata)
                                    if len(line_chunks) - 1 + len(expanded_chunks) > 20_000:
                                        raise RuntimeError(
                                            "WFS recovery would exceed 20,000 spatial fragments; "
                                            "extraction stopped to avoid uncontrolled expansion."
                                        )
                                    line_chunks[line_chunk_index:line_chunk_index + 1] = expanded_chunks
                                    candidate_count -= matched_count
                                    bbox_underflow_split_count += 1
                                    metadata["bbox_underflow_spatial_splits"] = bbox_underflow_split_count
                                    spatial_resplit = True
                                    break
                            if not features:
                                if matched_count is None and not page.get("hasMore"):
                                    break
                                raise RuntimeError(f"WFS returned an empty page at {offset} of {matched_count}; extraction stopped to avoid incompleteness.")
                            previous_feature_id_count = len(query_feature_ids)
                            query_feature_ids.update(page_feature_ids)
                            if matched_count is None and page.get("hasMore") and len(query_feature_ids) == previous_feature_id_count:
                                raise RuntimeError("WFS repeated identifiers in next pagination; stopped to avoid a loop or an incomplete download.")
                            if local_bbox_mode:
                                local_bbox_candidates += len(features)
                                chunk_local_bbox_candidates += len(features)
                                filtered_features = []
                                for feature in features:
                                    parcel_geometry = _close_polygon_rings(feature.get("geometry") or {})
                                    if _geometry_near_line(parcel_geometry, local_grid, local_reference_lat,
                                                           float(tolerance_m)):
                                        filtered_features.append({**feature, "geometry": parcel_geometry})
                                local_bbox_matches += len(filtered_features)
                                chunk_local_bbox_matches += len(filtered_features)
                                features = filtered_features
                            with _connect() as con:
                                _count, saved_keys = _save_features(con, source, airport_id, minutes, float(tolerance_m), digest, run_id, features)
                            relations += len(_add_unique_keys(matched_by_contour[minutes], saved_keys))
                            total_seen.update(saved_keys)
                            offset += received_page_count
                            received_count += received_page_count
                            if matched_count is None:
                                candidate_count += received_page_count
                                if candidate_count > 500_000:
                                    raise RuntimeError("WFS pagination exceeded the local 500,000 candidate-parcel limit; download stopped.")
                                unknown_page_state = _wfs_unknown_count_page_state(page, requested)
                                if unknown_page_state == "split":
                                    max_splits = int(source.get("wfs_max_bbox_underflow_splits", 256))
                                    if bbox_underflow_split_count >= max_splits:
                                        raise RuntimeError(
                                            f"WFS kept returning full pages without a next link after "
                                            f"{max_splits} spatial subdivisions; extraction stopped."
                                        )
                                    expanded_chunks = _expand_wfs_line_chunk(
                                        source, line_chunk, float(tolerance_m), metadata)
                                    if len(line_chunks) - 1 + len(expanded_chunks) > 20_000:
                                        raise RuntimeError(
                                            "WFS recovery would exceed 20,000 spatial fragments; "
                                            "extraction stopped to avoid uncontrolled expansion."
                                        )
                                    candidate_count -= received_count
                                    bbox_underflow_split_count += 1
                                    metadata["unknown_total_spatial_splits"] = bbox_underflow_split_count
                                    line_chunks[line_chunk_index:line_chunk_index + 1] = expanded_chunks
                                    spatial_resplit = True
                                    break
                                if unknown_page_state == "done":
                                    break
                            elif offset < matched_count and received_page_count < requested:
                                raise RuntimeError(f"WFS returned an incomplete page at {offset} of {matched_count}; extraction stopped.")
                        if spatial_resplit:
                            continue
                        if matched_count is not None and received_count != matched_count:
                            raise RuntimeError(f"WFS counted {matched_count} polygons but returned {received_count} while paging for {minutes} minutes.")
                        if matched_count is not None and len(query_feature_ids) != matched_count:
                            raise RuntimeError(
                                f"WFS counted {matched_count} entities, but pagination produced "
                                f"{len(query_feature_ids)} unique identifiers; extraction stopped."
                            )
                        line_chunk_index += 1
                    if source.get("wfs_filter_mode") in ("bbox_segment_local", "projected_bbox_local"):
                        metadata.setdefault("bbox_local_contours", []).append({
                            "minutes": minutes,
                            "candidate_feature_occurrences": local_bbox_candidates,
                            "locally_matching_occurrences_before_dedup": local_bbox_matches,
                            "unique_matching_parcels": len(matched_by_contour[minutes]),
                        })
                by_contour.append({"minutes": minutes, "matched_parcels": len(matched_by_contour[minutes])})
            minimum_matches = int(source.get("minimum_total_matching_parcels", 0))
            if minimum_matches > len(total_seen):
                raise RuntimeError(
                    f"The source returned only {len(total_seen)} local parcels; "
                    f"the configured control minimum is {minimum_matches}."
                )
        with _connect() as con:
            _activate_contours(con, airport_id, normalized, float(tolerance_m), source_id, run_id,
                               utc_now(), origin_json, matched_by_contour)
            con.execute("""
                UPDATE extraction_runs SET status='completed', completed_at=?, message=?,
                  matched_feature_count=?, relation_count=?, source_metadata_json=? WHERE run_id=?
            """, (utc_now(), "Spatial extraction completed.", len(total_seen), relations,
                  _json_bytes(metadata).decode(), run_id))
    except Exception as exc:
        safe_message = _redact_secret_text(exc)
        with _connect() as con:
            # Keep the previously published contour set intact if a refresh fails.
            # New relations use INSERT OR IGNORE, so this only removes rows unique to
            # the unsuccessful run and cannot erase an identical prior relation.
            _rollback_failed_extraction(con, run_id, safe_message, metadata, utc_now())
        raise RuntimeError(safe_message) from None
    return {
        "status": "completed",
        "run_id": run_id,
        "airport_id": airport_id,
        "source_id": source["id"],
        "source_name": source["dataset"],
        "provider": source["provider"],
        "license_status": source["license_status"],
        "attribution": source["attribution"],
        "metadata": metadata,
        "by_contour": by_contour,
        "unique_parcels": len(total_seen),
        "parcel_relations": relations,
    }


def parcel_data_for_airport(airport_id: str, tolerance_m: float = 10,
                            bbox: list[float] | None = None, limit: int = 3000) -> dict:
    if limit < 1 or limit > 5000:
        raise ValueError("The load limit must be between 1 and 5000 parcels.")
    if bbox is not None:
        if len(bbox) != 4:
            raise ValueError("bbox requires west,south,east,north.")
        west, south, east, north = map(float, bbox)
        if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
            raise ValueError("bbox must be in EPSG:4326 longitude/latitude.")
    else:
        west = south = east = north = None

    source = active_source_for_airport(airport_id)
    clauses = [
        "i.airport_id=?",
        "i.tolerance_m=?",
        "i.geometry_hash=c.geometry_hash",
        "c.run_id=(SELECT MAX(c2.run_id) FROM isochrone_contours c2 WHERE c2.airport_id=i.airport_id AND c2.tolerance_m=i.tolerance_m)",
    ]
    args: list = [airport_id, float(tolerance_m)]
    spatial_join = ""
    if bbox is not None:
        spatial_join = "JOIN parcel_rtree r ON r.parcel_id=p.parcel_id"
        clauses.extend(["r.minx<=?", "r.maxx>=?", "r.miny<=?", "r.maxy>=?"])
        args.extend([east, west, north, south])
    where = " AND ".join(clauses)
    base_clauses = list(clauses[:4])
    base_args = list(args[:2])
    with _connect() as con:
        visible_count = con.execute(f"""
            SELECT COUNT(DISTINCT p.parcel_id)
            FROM parcels p
            JOIN parcel_intersections i ON i.parcel_id=p.parcel_id
            JOIN isochrone_contours c ON c.airport_id=i.airport_id
              AND c.threshold_minutes=i.threshold_minutes AND c.tolerance_m=i.tolerance_m
            {spatial_join}
            WHERE {where}
        """, args).fetchone()[0]
        total_count = con.execute(f"""
            SELECT COUNT(DISTINCT p.parcel_id)
            FROM parcels p
            JOIN parcel_intersections i ON i.parcel_id=p.parcel_id
            JOIN isochrone_contours c ON c.airport_id=i.airport_id
              AND c.threshold_minutes=i.threshold_minutes AND c.tolerance_m=i.tolerance_m
            WHERE {' AND '.join(base_clauses)}
        """, base_args).fetchone()[0]
        rows = con.execute(f"""
            SELECT p.parcel_id,p.source_id,p.source_parcel_id,p.source_name,p.properties_json,p.geometry_json,p.area_ha,
                   GROUP_CONCAT(DISTINCT i.threshold_minutes) AS thresholds
            FROM parcels p
            JOIN parcel_intersections i ON i.parcel_id=p.parcel_id
            JOIN isochrone_contours c ON c.airport_id=i.airport_id
              AND c.threshold_minutes=i.threshold_minutes AND c.tolerance_m=i.tolerance_m
            {spatial_join}
            WHERE {where}
            GROUP BY p.parcel_id
            ORDER BY p.source_parcel_id
            LIMIT ?
        """, [*args, limit]).fetchall()
        contour_rows = con.execute("""
            SELECT threshold_minutes,geometry_json,updated_at FROM isochrone_contours
            WHERE airport_id=? AND tolerance_m=?
              AND run_id=(SELECT MAX(c2.run_id) FROM isochrone_contours c2 WHERE c2.airport_id=isochrone_contours.airport_id AND c2.tolerance_m=isochrone_contours.tolerance_m)
            ORDER BY threshold_minutes
        """, (airport_id, float(tolerance_m))).fetchall()

    features = []
    source_labels = set()
    for row in rows:
        properties = json.loads(row["properties_json"])
        thresholds = sorted(int(value) for value in (row["thresholds"] or "").split(",") if value)
        source_labels.add(row["source_name"])
        properties.update({
            "_parcel_source_id": row["source_id"],
            "_parcel_source_name": row["source_name"],
            "_parcel_source_key": row["source_parcel_id"],
            "_parcel_area_ha": row["area_ha"],
            "_parcel_thresholds": thresholds,
        })
        features.append({"type": "Feature", "id": row["parcel_id"],
                         "geometry": json.loads(row["geometry_json"]), "properties": properties})
    contours = []
    for row in contour_rows:
        geometry = json.loads(row["geometry_json"])
        contours.append({"type": "Feature", "geometry": geometry,
                         "properties": {"contour": row["threshold_minutes"], "metric": "time"}})
    source_name = " · ".join(sorted(source_labels)) if source_labels else (source["dataset"] if source else "")
    return {
        "airport_id": airport_id,
        "tolerance_m": tolerance_m,
        "total": total_count,
        "visible_total": visible_count,
        "loaded": len(features),
        "truncated": len(features) < visible_count,
        "source_name": source_name,
        "source": _public_source(source),
        "feature_collection": {"type": "FeatureCollection", "features": features},
        "contours": contours,
    }


def parcel_summary(airport_id: str | None = None) -> dict:
    params: list = []
    airport_clause = ""
    if airport_id:
        airport_clause = "AND i.airport_id=?"
        params.append(airport_id)
    with _connect() as con:
        by_airport = con.execute(f"""
            SELECT i.airport_id, COUNT(DISTINCT p.parcel_id) AS parcel_count,
                   COUNT(DISTINCT i.threshold_minutes) AS contour_count,
                   MAX(r.completed_at) AS last_extraction
            FROM parcel_intersections i
            JOIN parcels p ON p.parcel_id=i.parcel_id
            JOIN isochrone_contours c ON c.airport_id=i.airport_id
              AND c.threshold_minutes=i.threshold_minutes AND c.tolerance_m=i.tolerance_m
              AND c.geometry_hash=i.geometry_hash
            JOIN extraction_runs r ON r.run_id=i.source_run_id
            WHERE i.tolerance_m=10 {airport_clause}
              AND c.run_id=(SELECT MAX(c2.run_id) FROM isochrone_contours c2 WHERE c2.airport_id=i.airport_id AND c2.tolerance_m=i.tolerance_m)
            GROUP BY i.airport_id ORDER BY i.airport_id
        """, params).fetchall()
        db_totals = con.execute("SELECT COUNT(*) AS parcels FROM parcels").fetchone()
        recent = con.execute("""
            SELECT run_id,airport_id,source_id,started_at,completed_at,status,message,
                   matched_feature_count,relation_count FROM extraction_runs
            ORDER BY run_id DESC LIMIT 10
        """).fetchall()
    return {
        "database": str(DB_PATH),
        "stored_unique_source_parcels": db_totals["parcels"],
        "airports": [dict(row) for row in by_airport],
        "recent_runs": [dict(row) for row in recent],
        "sources": all_source_statuses(),
    }

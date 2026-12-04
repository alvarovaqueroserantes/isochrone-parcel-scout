import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import shapefile
from pyproj import Transformer

import parcel_pipeline


class ShapefileSnapshotSourceTests(unittest.TestCase):
    def test_streams_all_records_and_persists_only_parcels_touching_contour(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source_root = root / "source"
            source_root.mkdir()
            data_dir = root / "data"
            db_path = data_dir / "parcels.sqlite3"
            archive_path = root / "regional.zip"

            to_source = Transformer.from_crs("EPSG:4326", "EPSG:2100", always_xy=True)

            def project_ring(points):
                return [to_source.transform(lon, lat) for lon, lat in points]

            writer = shapefile.Writer(str(source_root / "Example"), shapeType=shapefile.POLYGON)
            writer.field("KAEK", "C", size=40)
            writer.poly([project_ring([
                (23.959, 37.999), (23.961, 37.999),
                (23.961, 38.001), (23.959, 38.001), (23.959, 37.999),
            ])])
            writer.record("touching-parcel")
            writer.poly([project_ring([
                (24.299, 37.999), (24.301, 37.999),
                (24.301, 38.001), (24.299, 38.001), (24.299, 37.999),
            ])])
            writer.record("outside-parcel")
            writer.close()
            (source_root / "Example.prj").write_text("test Greek grid CRS", encoding="utf-8")
            with ZipFile(archive_path, "w", compression=ZIP_DEFLATED) as archive:
                for suffix in (".shp", ".shx", ".dbf", ".prj"):
                    file_path = source_root / f"Example{suffix}"
                    archive.write(file_path, file_path.name)

            source = {
                "id": "test-regional-parcels",
                "dataset": "Synthetic regional parcels",
                "source_id_field": "KAEK",
                "query_fields": ["KAEK"],
                "source_crs": "EPSG:2100",
                "shapefile_member_prefix": "Example",
                "max_uncompressed_bytes": 1_000_000,
                "bbox_safety_pad_m": 100,
            }
            contour = {
                "minutes": 15,
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [23.95, 37.99], [23.96, 37.99], [23.96, 38.01],
                        [23.95, 38.01], [23.95, 37.99],
                    ]],
                },
            }

            with patch.object(parcel_pipeline, "DATA_DIR", data_dir), \
                    patch.object(parcel_pipeline, "DB_PATH", db_path), \
                    patch.object(parcel_pipeline, "_download_shapefile_zip_snapshot",
                                 return_value=(archive_path, {"cache": "test"})):
                parcel_pipeline.initialize_db()
                with parcel_pipeline._connect() as con:
                    run_id = con.execute("""
                        INSERT INTO extraction_runs(airport_id,source_id,started_at,status,tolerance_m,contours_json)
                        VALUES(?,?,?,?,?,?)
                    """, ("TST", source["id"], parcel_pipeline.utc_now(), "running", 0, "[15]")).lastrowid

                metadata, by_contour, unique_keys, relations, _ = parcel_pipeline._extract_shapefile_zip_snapshot(
                    source, "TST", [(15, contour["geometry"])], 0, run_id)

                with parcel_pipeline._connect() as con:
                    parcel_rows = con.execute(
                        "SELECT source_parcel_id FROM parcels ORDER BY source_parcel_id"
                    ).fetchall()
                    relation_count = con.execute("SELECT COUNT(*) FROM parcel_intersections").fetchone()[0]

            self.assertEqual(2, metadata["feature_count_scanned"])
            self.assertEqual([{"minutes": 15, "matched_parcels": 1}], by_contour)
            self.assertEqual({"touching-parcel"}, unique_keys)
            self.assertEqual(1, relations)
            self.assertEqual([("touching-parcel",)], [tuple(row) for row in parcel_rows])
            self.assertEqual(1, relation_count)


if __name__ == "__main__":
    unittest.main()

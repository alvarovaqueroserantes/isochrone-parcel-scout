import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import parcel_pipeline


class IsochronesOnlyTests(unittest.TestCase):
    def test_route_can_be_saved_without_publishing_parcel_matches(self):
        geometry = {
            "type": "Polygon",
            "coordinates": [[[10, 10], [11, 10], [11, 11], [10, 11], [10, 10]]],
        }
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "isochrones-only.sqlite3"
            with patch.object(parcel_pipeline, "DB_PATH", db_path), patch.object(
                parcel_pipeline, "active_source_for_airport",
                return_value={"id": "example-parcel-source"},
            ):
                parcel_pipeline.initialize_db()
                result = parcel_pipeline.save_isochrones_only(
                    "TST", [{"minutes": 15, "geometry": geometry}], 10,
                    {"lat": 10.5, "lon": 10.5, "routing_enabled": True},
                )
                with closing(parcel_pipeline._connect()) as con:
                    run = con.execute(
                        "SELECT status,source_id,matched_feature_count,relation_count "
                        "FROM extraction_runs WHERE run_id=?", (result["run_id"],)
                    ).fetchone()
                    contour = con.execute(
                        "SELECT source_id,geometry_hash FROM isochrone_contours WHERE airport_id='TST'"
                    ).fetchone()
                    parcel_count = con.execute("SELECT COUNT(*) FROM parcels").fetchone()[0]

        self.assertEqual(result["status"], "isochrones_only")
        self.assertEqual(tuple(run), ("isochrones_only", "example-parcel-source", 0, 0))
        self.assertEqual(contour[0], "")
        self.assertEqual(contour[1], parcel_pipeline._contour_hash(15, 10.0, geometry))
        self.assertEqual(parcel_count, 0)


if __name__ == "__main__":
    unittest.main()

import json
import gc
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import parcel_pipeline


class SuccessfulRefreshReplacesRelationsTests(unittest.TestCase):
    def test_unchanged_contour_keeps_current_matches_and_prunes_stale_ones(self):
        geometry = {
            "type": "Polygon",
            "coordinates": [[[0, 0], [0.01, 0], [0.01, 0.01], [0, 0.01], [0, 0]]],
        }
        source = {
            "id": "test-source",
            "dataset": "Test Parcels",
            "source_id_field": "pid",
            "query_fields": ["pid"],
        }
        digest = parcel_pipeline._contour_hash(15, 10, geometry)
        obsolete = {"type": "Feature", "properties": {"pid": "obsolete"}, "geometry": geometry}
        current = {"type": "Feature", "properties": {"pid": "current"}, "geometry": geometry}

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "refresh.sqlite3"
            with patch.object(parcel_pipeline, "DB_PATH", db_path):
                parcel_pipeline.initialize_db()
                with closing(parcel_pipeline._connect()) as con:
                    con.execute(
                        """INSERT INTO extraction_runs
                           (run_id,airport_id,source_id,started_at,status,tolerance_m,contours_json)
                           VALUES(1,'TST','test-source','2026-10-04T00:00:00Z','completed',10,'[15]')"""
                    )
                    parcel_pipeline._save_features(
                        con, source, "TST", 15, 10, digest, 1, [obsolete, current]
                    )
                    con.execute(
                        """INSERT INTO isochrone_contours
                           (airport_id,threshold_minutes,tolerance_m,geometry_hash,geometry_json,
                            source_id,run_id,updated_at)
                           VALUES('TST',15,10,?,?, 'test-source',1,'2026-10-04T00:00:00Z')""",
                        (digest, json.dumps(geometry)),
                    )
                    con.execute(
                        """INSERT INTO extraction_runs
                           (run_id,airport_id,source_id,started_at,status,tolerance_m,contours_json)
                           VALUES(2,'TST','test-source','2026-10-04T00:01:00Z','running',10,'[15]')"""
                    )
                    # Re-saving a still-matching parcel is ignored by the
                    # relation uniqueness key until the successful commit.
                    parcel_pipeline._save_features(
                        con, source, "TST", 15, 10, digest, 2, [current]
                    )
                    parcel_pipeline._activate_contours(
                        con, "TST", [(15, geometry)], 10, "test-source", 2,
                        "2026-10-04T00:02:00Z", matched_by_contour={15: {"current"}},
                    )
                    con.commit()

                with closing(parcel_pipeline._connect()) as con:
                    rows = con.execute(
                        """SELECT p.source_parcel_id,i.source_run_id
                           FROM parcel_intersections i JOIN parcels p USING(parcel_id)
                           WHERE i.airport_id='TST'"""
                    ).fetchall()
                    parcel_count = con.execute(
                        "SELECT COUNT(*) FROM parcels WHERE source_id='test-source'"
                    ).fetchone()[0]
                self.assertEqual([tuple(row) for row in rows], [("current", 2)])
                self.assertEqual(parcel_count, 1)
                gc.collect()


if __name__ == "__main__":
    unittest.main()

import json
import gc
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import parcel_pipeline


class NoSourcePreservesSavedDataTests(unittest.TestCase):
    def test_failed_refresh_removes_unpublished_matches_and_reports_zero_counts(self):
        geometry = {
            "type": "Polygon",
            "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
        }
        source = {"id": "test-source", "dataset": "Test Parcels", "source_id_field": "pid",
                  "query_fields": ["pid"]}
        digest = parcel_pipeline._contour_hash(15, 10.0, geometry)

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "failed-refresh.sqlite3"
            with patch.object(parcel_pipeline, "DB_PATH", db_path):
                parcel_pipeline.initialize_db()
                with closing(parcel_pipeline._connect()) as con:
                    for run_id, status, started_at in (
                        (1, "completed", "2026-10-04T00:00:00Z"),
                        (2, "running", "2026-10-04T00:01:00Z"),
                    ):
                        con.execute(
                            """INSERT INTO extraction_runs
                               (run_id,airport_id,source_id,started_at,status,tolerance_m,contours_json)
                               VALUES(?, 'TST', 'test-source', ?, ?, 10, '[15]')""",
                            (run_id, started_at, status),
                        )
                    parcel_pipeline._save_features(
                        con, source, "TST", 15, 10, digest, 1,
                        [{"properties": {"pid": "published"}, "geometry": geometry}],
                    )
                    parcel_pipeline._save_features(
                        con, source, "TST", 15, 10, digest, 2,
                        [{"properties": {"pid": "unpublished"}, "geometry": geometry}],
                    )
                    parcel_pipeline._rollback_failed_extraction(
                        con, 2, "source failed", {}, "2026-10-04T00:02:00Z",
                    )
                    con.commit()

                with closing(parcel_pipeline._connect()) as con:
                    current_ids = [row[0] for row in con.execute(
                        "SELECT p.source_parcel_id FROM parcels p JOIN parcel_intersections i USING(parcel_id)"
                    )]
                    run = con.execute(
                        "SELECT status,matched_feature_count,relation_count FROM extraction_runs WHERE run_id=2"
                    ).fetchone()
                self.assertEqual(current_ids, ["published"])
                self.assertEqual(tuple(run), ("failed", 0, 0))
            gc.collect()

    def test_no_source_run_keeps_last_successful_contour_and_parcel_match(self):
        geometry = {
            "type": "Polygon",
            "coordinates": [[[-1, 0], [1, 0], [1, 1], [-1, 1], [-1, 0]]],
        }
        digest = parcel_pipeline._contour_hash(15, 10.0, geometry)
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "test.sqlite3"
            with patch.object(parcel_pipeline, "DB_PATH", db_path), patch.object(
                parcel_pipeline, "active_source_for_airport", return_value=None
            ):
                parcel_pipeline.initialize_db()
                with closing(parcel_pipeline._connect()) as con:
                    con.execute(
                        """INSERT INTO extraction_runs
                           (run_id,airport_id,source_id,started_at,status,tolerance_m,contours_json)
                           VALUES(1,'AKL','nz-linz-primary-parcels','2026-10-04T00:00:00Z',
                                  'completed',10,'[15]')"""
                    )
                    con.execute(
                        """INSERT INTO isochrone_contours
                           (airport_id,threshold_minutes,tolerance_m,geometry_hash,geometry_json,
                            source_id,run_id,updated_at)
                           VALUES('AKL',15,10,? ,?,'nz-linz-primary-parcels',
                                  1,'2026-10-04T00:00:00Z')""",
                        (digest, json.dumps(geometry)),
                    )
                    con.execute(
                        """INSERT INTO parcels
                           (parcel_id,source_id,source_parcel_id,source_name,properties_json,
                            geometry_json,minx,maxx,miny,maxy,first_seen_at,last_seen_at)
                           VALUES(1,'nz-linz-primary-parcels','p1','NZ Primary Parcels','{}','{}',
                                  0,1,0,1,'2026-10-04T00:00:00Z','2026-10-04T00:00:00Z')"""
                    )
                    con.execute(
                        """INSERT INTO parcel_intersections
                           (parcel_id,airport_id,threshold_minutes,tolerance_m,geometry_hash,
                            source_run_id,matched_at)
                           VALUES(1,'AKL',15,10,?,1,'2026-10-04T00:00:00Z')""", (digest,)
                    )
                    con.commit()

                result = parcel_pipeline.extract_for_airport(
                    "AKL", [{"minutes": 15, "geometry": geometry}], 10
                )

                self.assertEqual(result["status"], "no_source")
                with closing(parcel_pipeline._connect()) as con:
                    contour = con.execute(
                        "SELECT geometry_hash,run_id FROM isochrone_contours WHERE airport_id='AKL'"
                    ).fetchone()
                    relation_count = con.execute(
                        "SELECT COUNT(*) FROM parcel_intersections WHERE airport_id='AKL'"
                    ).fetchone()[0]
                self.assertEqual(tuple(contour), (digest, 2))
                self.assertEqual(relation_count, 1)
                gc.collect()


if __name__ == "__main__":
    unittest.main()

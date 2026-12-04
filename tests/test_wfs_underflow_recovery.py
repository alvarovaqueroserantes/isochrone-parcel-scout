import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import parcel_pipeline


class ProjectedWFSUnderflowRecoveryTests(unittest.TestCase):
    def test_transient_page_failure_spatially_retries_children(self):
        source = {
            "id": "test-cadastral-wfs",
            "dataset": "Test cadastral parcels",
            "provider": "Test provider",
            "service_type": "OGC WFS 2.0",
            "airport_ids": ["TST"],
            "query_fields": ["pid"],
            "source_id_field": "pid",
            "geometry_field": "geom",
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:5514",
            "page_size": 10,
            "minimum_total_matching_parcels": 1,
            "license_status": "Test only",
            "attribution": "Test only",
        }
        contour = {"type": "Polygon", "coordinates": [[
            [14.42, 50.08], [14.43, 50.08], [14.43, 50.09],
            [14.42, 50.09], [14.42, 50.08],
        ]]}
        page_calls = []

        def matched_count(_source, _filter, line, _tolerance, _metadata):
            return 4 if len(line["paths"][0]) == 5 else 2

        def feature_page(_source, _filter, offset, count, _metadata, line, _tolerance):
            is_parent = len(line["paths"][0]) == 5
            page_calls.append(is_parent)
            if is_parent:
                raise RuntimeError("The WFS source responded HTTP 502.")
            first = line["paths"][0][0] == [14.42, 50.08]
            ids = ["p1", "p2"] if first else ["p3", "p4"]
            return {
                "type": "FeatureCollection",
                "totalFeatures": 2,
                "features": [{
                    "type": "Feature", "id": pid, "properties": {"pid": pid},
                    "geometry": contour,
                } for pid in ids],
            }

        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "recovery.sqlite3"
            with patch.object(parcel_pipeline, "DB_PATH", db_path), \
                    patch.object(parcel_pipeline, "active_source_for_airport", return_value=source), \
                    patch("parcel_pipeline._wfs_metadata", return_value={"geometry_field": "geom"}), \
                    patch("parcel_pipeline._wfs_matched_count", side_effect=matched_count), \
                    patch("parcel_pipeline._wfs_feature_page", side_effect=feature_page):
                parcel_pipeline.initialize_db()
                result = parcel_pipeline.extract_for_airport(
                    "TST", [{"minutes": 15, "geometry": contour}], 10,
                )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["unique_parcels"], 4)
        self.assertEqual(result["metadata"]["bbox_request_recovery_splits"], 1)
        self.assertEqual(page_calls, [True, False, False])

    def test_incomplete_bbox_response_is_spatially_requeried_before_publishing(self):
        source = {
            "id": "test-cadastral-wfs",
            "dataset": "Test cadastral parcels",
            "provider": "Test provider",
            "service_type": "OGC WFS 2.0",
            "airport_ids": ["TST"],
            "query_fields": ["pid"],
            "source_id_field": "pid",
            "geometry_field": "geom",
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:5514",
            "page_size": 100,
            "minimum_total_matching_parcels": 1,
            "license_status": "Test only",
            "attribution": "Test only",
        }
        contour = {
            "type": "Polygon",
            "coordinates": [[[14.42, 50.08], [14.43, 50.08], [14.43, 50.09],
                             [14.42, 50.09], [14.42, 50.08]]],
        }
        parcel_geometry = {
            "type": "Polygon",
            "coordinates": [[[14.42, 50.08], [14.43, 50.08], [14.43, 50.09],
                             [14.42, 50.09], [14.42, 50.08]]],
        }
        page_calls = []

        def line_chunks(_source, line, _tolerance, _metadata=None):
            return [line]

        def matched_count(_source, _filter, line, _tolerance, _metadata):
            return 4 if len(line["paths"][0]) == 5 else 2

        def feature_page(_source, _filter, _offset, count, _metadata, line, _tolerance):
            is_parent = len(line["paths"][0]) == 5
            page_calls.append((is_parent, count))
            ids = ["p1", "p2", "p3"] if is_parent else (
                ["p1", "p2"] if line["paths"][0][0] == [14.42, 50.08]
                else ["p3", "p4"]
            )
            return {
                "type": "FeatureCollection",
                "totalFeatures": 4 if is_parent else 2,
                "features": [{
                    "type": "Feature",
                    "id": pid,
                    "properties": {"pid": pid},
                    "geometry": parcel_geometry,
                } for pid in ids],
            }

        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "underflow.sqlite3"
            with patch.object(parcel_pipeline, "DB_PATH", db_path), \
                    patch.object(parcel_pipeline, "active_source_for_airport", return_value=source), \
                    patch("parcel_pipeline._wfs_metadata", return_value={"geometry_field": "geom"}), \
                    patch("parcel_pipeline._wfs_query_line_chunks", side_effect=line_chunks), \
                    patch("parcel_pipeline._wfs_matched_count", side_effect=matched_count), \
                    patch("parcel_pipeline._wfs_feature_page", side_effect=feature_page):
                parcel_pipeline.initialize_db()
                result = parcel_pipeline.extract_for_airport(
                    "TST", [{"minutes": 15, "geometry": contour}], 10,
                )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["unique_parcels"], 4)
        self.assertEqual(result["metadata"]["bbox_underflow_spatial_splits"], 1)
        self.assertEqual(page_calls, [(True, 4), (False, 2), (False, 2)])

    def test_gml_count_mismatch_retries_spatially_before_publishing(self):
        source = {
            "id": "test-cadastral-wfs",
            "dataset": "Test cadastral parcels",
            "provider": "Test provider",
            "service_type": "OGC WFS 2.0",
            "airport_ids": ["TST"],
            "query_fields": ["pid"],
            "source_id_field": "pid",
            "geometry_field": "geom",
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:5514",
            "page_size": 100,
            "minimum_total_matching_parcels": 1,
            "license_status": "Test only",
            "attribution": "Test only",
        }
        contour = {
            "type": "Polygon",
            "coordinates": [[[14.42, 50.08], [14.43, 50.08], [14.43, 50.09],
                             [14.42, 50.09], [14.42, 50.08]]],
        }
        parcel_geometry = {
            "type": "Polygon",
            "coordinates": [[[14.42, 50.08], [14.43, 50.08], [14.43, 50.09],
                             [14.42, 50.09], [14.42, 50.08]]],
        }
        page_calls = []

        def line_chunks(_source, line, _tolerance, _metadata=None):
            return [line]

        def matched_count(_source, _filter, line, _tolerance, _metadata):
            return 4 if len(line["paths"][0]) == 5 else 2

        def feature_page(_source, _filter, _offset, count, _metadata, line, _tolerance):
            is_parent = len(line["paths"][0]) == 5
            page_calls.append((is_parent, count))
            if is_parent:
                raise RuntimeError(
                    "WFS GML reported 4 features returned but could be parsed 3; extraction stopped."
                )
            ids = ["p1", "p2"] if line["paths"][0][0] == [14.42, 50.08] else ["p3", "p4"]
            return {
                "type": "FeatureCollection",
                "totalFeatures": 2,
                "features": [{
                    "type": "Feature",
                    "id": pid,
                    "properties": {"pid": pid},
                    "geometry": parcel_geometry,
                } for pid in ids],
            }

        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "gml-underflow.sqlite3"
            with patch.object(parcel_pipeline, "DB_PATH", db_path), \
                    patch.object(parcel_pipeline, "active_source_for_airport", return_value=source), \
                    patch("parcel_pipeline._wfs_metadata", return_value={"geometry_field": "geom"}), \
                    patch("parcel_pipeline._wfs_query_line_chunks", side_effect=line_chunks), \
                    patch("parcel_pipeline._wfs_matched_count", side_effect=matched_count), \
                    patch("parcel_pipeline._wfs_feature_page", side_effect=feature_page):
                parcel_pipeline.initialize_db()
                result = parcel_pipeline.extract_for_airport(
                    "TST", [{"minutes": 15, "geometry": contour}], 10,
                )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["unique_parcels"], 4)
        self.assertEqual(result["metadata"]["bbox_request_recovery_splits"], 1)
        self.assertEqual(page_calls, [(True, 4), (False, 2), (False, 2)])


if __name__ == "__main__":
    unittest.main()

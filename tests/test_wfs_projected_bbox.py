import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

import parcel_pipeline


class ProjectedWFSQueryTests(unittest.TestCase):
    line = {
        "paths": [[[14.42, 50.08], [14.421, 50.081]]],
        "spatialReference": {"wkid": 4326},
    }

    def test_bbox_uses_cadastral_service_crs_with_metre_padding(self):
        source = {"wfs_bbox_crs": "EPSG:5514"}
        parts = parcel_pipeline._wfs_projected_bbox(source, self.line, 10).split(",")
        minx, miny, maxx, maxy = map(float, parts[:4])
        self.assertEqual(parts[4], "EPSG:5514")
        self.assertAlmostEqual(minx, -743021.723, places=2)
        self.assertAlmostEqual(miny, -1043833.181, places=2)
        self.assertLess(maxx - minx, 120)
        self.assertLess(maxy - miny, 125)

    def test_geographic_bbox_converts_metre_tolerance_to_degrees(self):
        source = {"wfs_bbox_crs": "EPSG:4326"}
        parts = parcel_pipeline._wfs_projected_bbox(source, self.line, 10).split(",")
        minx, miny, maxx, maxy = map(float, parts[:4])
        self.assertEqual(parts[4], "EPSG:4326")
        self.assertLess(minx, 14.42)
        self.assertLess(miny, 50.08)
        self.assertGreater(maxx, 14.421)
        self.assertGreater(maxy, 50.081)

    def test_geographic_bbox_can_apply_authority_yx_axis_order(self):
        xy = parcel_pipeline._wfs_projected_bbox(
            {"wfs_bbox_crs": "EPSG:4326"}, self.line, 10).split(",")
        yx = parcel_pipeline._wfs_projected_bbox(
            {"wfs_bbox_crs": "EPSG:4326", "wfs_bbox_axis_order": "yx"},
            self.line, 10).split(",")
        self.assertEqual(yx[:4], [xy[1], xy[0], xy[3], xy[2]])
        self.assertEqual(yx[4], "EPSG:4326")

    def test_geographic_bbox_area_limit_uses_square_metres_and_respects_yx(self):
        source = {
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:4326",
            "wfs_bbox_axis_order": "yx",
            "wfs_bbox_max_area_m2": 1_000_000,
            "line_query_chunk_vertices": 25,
        }
        bbox = [float(value) for value in parcel_pipeline._wfs_projected_bbox(
            source, {"paths": [[[114.15, 22.31], [114.18, 22.32]]]}, 10
        ).split(",")[:4]]
        self.assertGreater(parcel_pipeline._wfs_bbox_area_m2(source, bbox), 1_000_000)

        chunks = parcel_pipeline._wfs_query_line_chunks(
            source, {"paths": [[[114.15, 22.31], [114.18, 22.32]]]}, 10
        )
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            chunk_bbox = [float(value) for value in parcel_pipeline._wfs_projected_bbox(
                source, chunk, 10
            ).split(",")[:4]]
            self.assertLessEqual(parcel_pipeline._wfs_bbox_area_m2(source, chunk_bbox), 1_000_000)

    def test_projected_feature_is_transformed_and_properties_are_allowlisted(self):
        source = {
            "wfs_response_crs": "EPSG:5514",
            "wfs_only_allowlisted_properties": True,
            "query_fields": ["id"],
            "source_id_field": "id",
        }
        page = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"id": 42, "stroke": "#000000"},
                "geometry": {"type": "Point", "coordinates": [-743000, -1040000]},
            }],
        }
        result = parcel_pipeline._wfs_finalize_feature_page(source, page)
        feature = result["features"][0]
        self.assertEqual(feature["properties"], {"id": 42})
        lon, lat = feature["geometry"]["coordinates"]
        self.assertTrue(14.0 < lon < 15.0)
        self.assertTrue(49.0 < lat < 51.0)

    def test_provider_bbox_area_limit_recursively_splits_long_segments(self):
        source = {
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:5514",
            "line_query_chunk_vertices": 25,
            "wfs_bbox_max_area_m2": 100_000,
        }
        long_line = {"paths": [[[14.42, 50.08], [14.52, 50.18]]],
                     "spatialReference": {"wkid": 4326}}
        chunks = parcel_pipeline._wfs_query_line_chunks(source, long_line, 10)
        self.assertGreater(len(chunks), 2)
        for chunk in chunks:
            bounds = [float(value) for value in parcel_pipeline._wfs_projected_bbox(
                source, chunk, 10).split(",")[:4]]
            self.assertLessEqual((bounds[2] - bounds[0]) * (bounds[3] - bounds[1]), 100_000)
        self.assertEqual(chunks[0]["paths"][0][0], long_line["paths"][0][0])
        self.assertEqual(chunks[-1]["paths"][0][-1], long_line["paths"][0][-1])
        for left, right in zip(chunks, chunks[1:]):
            self.assertEqual(left["paths"][0][-1], right["paths"][0][0])

    def test_feature_limit_split_preserves_endpoints_and_shared_midpoint(self):
        source = {"wfs_bbox_crs": "EPSG:25830"}
        parts = parcel_pipeline._split_wfs_line_chunk(source, self.line)
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0]["paths"][0][0], self.line["paths"][0][0])
        self.assertEqual(parts[1]["paths"][0][-1], self.line["paths"][0][-1])
        self.assertEqual(parts[0]["paths"][0][-1], parts[1]["paths"][0][0])
        self.assertNotEqual(parts[0]["paths"][0][-1], self.line["paths"][0][0])
        self.assertNotEqual(parts[0]["paths"][0][-1], self.line["paths"][0][-1])

    def test_feature_limit_split_bisects_a_multi_vertex_chunk_without_gap(self):
        source = {"wfs_bbox_crs": "EPSG:25830"}
        parts = parcel_pipeline._split_wfs_line_chunk(source, {
            "paths": [[[14.42, 50.08], [14.421, 50.081], [14.422, 50.082], [14.423, 50.083]]],
            "spatialReference": {"wkid": 4326},
        })
        self.assertEqual(parts[0]["paths"][0][0], [14.42, 50.08])
        self.assertEqual(parts[0]["paths"][0][-1], parts[1]["paths"][0][0])
        self.assertEqual(parts[1]["paths"][0][-1], [14.423, 50.083])

    def test_recovery_split_reapplies_bbox_area_limits_to_both_children(self):
        source = {
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:5514",
            "line_query_chunk_vertices": 25,
            "wfs_bbox_max_area_m2": 50_000,
        }
        long_chunk = {"paths": [[[14.42, 50.08], [14.52, 50.18]]],
                      "spatialReference": {"wkid": 4326}}
        parts = parcel_pipeline._expand_wfs_line_chunk(source, long_chunk, 10)
        self.assertGreaterEqual(len(parts), 2)
        for part in parts:
            bounds = [float(value) for value in parcel_pipeline._wfs_projected_bbox(
                source, part, 10).split(",")[:4]]
            self.assertLessEqual((bounds[2] - bounds[0]) * (bounds[3] - bounds[1]), 50_000)

    def test_projected_bbox_hits_request_declares_bbox_crs(self):
        source = {
            "dataset": "CP:CadastralParcel",
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:25830",
            "wfs_response_crs": "EPSG:25830",
        }
        response = ET.Element("{http://www.opengis.net/wfs/2.0}FeatureCollection",
                              {"numberMatched": "9"})
        with patch("parcel_pipeline._wfs_request", return_value=response) as request:
            count = parcel_pipeline._wfs_matched_count(source, None, self.line, 10, {})
        self.assertEqual(count, 9)
        self.assertEqual(request.call_args.args[1]["srsName"], "EPSG:25830")
        self.assertEqual(request.call_args.kwargs["expect_json"], False)

    def test_projected_bbox_hits_request_uses_configured_yx_axis_order(self):
        source = {
            "dataset": "cp:CadastralParcel",
            "wfs_filter_mode": "projected_bbox_local",
            "wfs_bbox_crs": "EPSG:4326",
            "wfs_bbox_axis_order": "yx",
            "wfs_response_crs": "EPSG:4326",
        }
        response = ET.Element("{http://www.opengis.net/wfs/2.0}FeatureCollection",
                              {"numberMatched": "4"})
        with patch("parcel_pipeline._wfs_request", return_value=response) as request:
            count = parcel_pipeline._wfs_matched_count(source, None, self.line, 10, {})
        expected = parcel_pipeline._wfs_projected_bbox(source, self.line, 10)
        self.assertEqual(count, 4)
        self.assertEqual(request.call_args.args[1]["bbox"], expected)
        self.assertEqual(request.call_args.args[1]["bbox"].split(",")[0],
                         parcel_pipeline._wfs_projected_bbox(
                             {"wfs_bbox_crs": "EPSG:4326"}, self.line, 10).split(",")[1])

    def test_transient_server_errors_can_trigger_spatial_recovery(self):
        for message in (
            "The WFS source responded HTTP 502.",
            "The WFS source responded HTTP 413.",
            "The WFS source timed out after 2 attempts.",
            "The WFS response exceeds the local limit of 25 MB.",
            "WFS GML reported 92 features returned but could be parsed 91; extraction stopped.",
        ):
            self.assertTrue(parcel_pipeline._wfs_request_error_is_retryable(RuntimeError(message)))
        for message in (
            "The WFS source responded HTTP 403.",
            "WFS did not report the number of matching parcels.",
        ):
            self.assertFalse(parcel_pipeline._wfs_request_error_is_retryable(RuntimeError(message)))


if __name__ == "__main__":
    unittest.main()

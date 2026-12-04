import json
import unittest
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import call, patch

import parcel_pipeline


class ArcGISResilienceTests(unittest.TestCase):
    def test_request_retries_provider_not_found_html_before_failing_closed(self):
        not_found = HTTPError(
            "https://example.test/query", 404, "not found", {},
            BytesIO(b"<div>The specified URL cannot be found.</div>"),
        )
        success = BytesIO(json.dumps({"objectIds": [9]}).encode("utf-8"))
        with patch.object(parcel_pipeline, "urlopen", side_effect=[not_found, success]), \
                patch.object(parcel_pipeline.time, "sleep") as sleep:
            result = parcel_pipeline._arcgis_request(
                "https://example.test/query", {"f": "json"}, attempts=2,
                retry_base_seconds=0, request_delay_seconds=0,
            )
        self.assertEqual(result, {"objectIds": [9]})
        self.assertEqual(sleep.call_args_list, [call(0), call(0.1)])

    def test_request_retries_transient_http_error(self):
        success = BytesIO(json.dumps({"objectIds": [1]}).encode("utf-8"))
        transient = HTTPError("https://example.test/query", 503, "busy", {}, BytesIO(b"try later"))
        with patch.object(parcel_pipeline, "urlopen", side_effect=[transient, success]), \
                patch.object(parcel_pipeline.time, "sleep") as sleep:
            result = parcel_pipeline._arcgis_request("https://example.test/query", {"f": "json"})
        self.assertEqual(result, {"objectIds": [1]})
        self.assertEqual(sleep.call_args_list[0].args, (1.0,))

    def test_service_unavailable_403_is_retried_with_a_short_error_message(self):
        unavailable = HTTPError(
            "https://example.test/query", 403, "service unavailable", {},
            BytesIO(b"<html><head><title>Service unavailable</title></head><body>retry later</body></html>"),
        )
        success = BytesIO(json.dumps({"objectIds": [4]}).encode("utf-8"))
        with patch.object(parcel_pipeline, "urlopen", side_effect=[unavailable, success]), \
                patch.object(parcel_pipeline.time, "sleep") as sleep:
            result = parcel_pipeline._arcgis_request(
                "https://example.test/query", {"f": "json"}, attempts=2,
                retry_base_seconds=0, request_delay_seconds=0,
            )
        self.assertEqual(result, {"objectIds": [4]})
        self.assertEqual(sleep.call_args_list, [call(0), call(0.1)])

    def test_non_transient_403_is_not_retried(self):
        forbidden = HTTPError("https://example.test/query", 403, "forbidden", {}, BytesIO(b"denied"))
        with patch.object(parcel_pipeline, "urlopen", side_effect=[forbidden]) as request, \
                patch.object(parcel_pipeline.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "HTTP 403: denied"):
                parcel_pipeline._arcgis_request("https://example.test/query", {"f": "json"}, attempts=4)
        self.assertEqual(request.call_count, 1)

    def test_large_feature_chunk_splits_after_transient_server_error(self):
        source = {
            "service_url": "https://example.test/FeatureServer/0",
            "query_fields": ["parcel_id"],
            "arcgis_request_attempts": 1,
        }
        metadata = {"object_id_field": "OBJECTID"}
        chunks = []

        def fake_request(_url, params, **_kwargs):
            query = params["where"].split(" IN (")[1].rstrip(")")
            ids = [int(value) for value in query.split(",")]
            chunks.append(ids)
            if len(ids) > 1:
                raise RuntimeError("ArcGIS responded HTTP 504: timeout")
            return {"features": [{"type": "Feature", "properties": {"OBJECTID": ids[0]},
                                  "geometry": {"type": "Polygon", "coordinates": []}}]}

        with patch.object(parcel_pipeline, "_arcgis_request", side_effect=fake_request):
            features = parcel_pipeline._fetch_feature_chunk(source, [1, 2, 3, 4], metadata)
        self.assertEqual(len(features), 4)
        self.assertEqual([feature["properties"]["OBJECTID"] for feature in features], [1, 2, 3, 4])
        self.assertIn([1, 2, 3, 4], chunks)
        leaves = [ids for ids in chunks if len(ids) == 1]
        self.assertEqual(leaves, [[1], [2], [3], [4]])

    def test_boundary_id_query_splits_after_transient_server_error(self):
        source = {
            "service_url": "https://example.test/MapServer/0",
            "line_query_chunk_vertices": 150,
            "arcgis_request_attempts": 1,
        }
        metadata = {"supports_query_distance": True}
        queried_paths = []

        def fake_request(_url, params, **_kwargs):
            coordinates = json.loads(params["geometry"])["paths"][0]
            queried_paths.append(coordinates)
            if len(coordinates) > 3:
                raise RuntimeError("ArcGIS 500: Error performing query operation")
            return {"objectIds": [int(coordinates[0][0]), int(coordinates[-1][0])]}

        line = {"type": "MultiLineString", "coordinates": [], "paths": [[
            [0, 0], [1, 0], [2, 0], [3, 0], [4, 0]
        ]], "spatialReference": {"wkid": 4326}}
        with patch.object(parcel_pipeline, "_arcgis_request", side_effect=fake_request):
            ids = parcel_pipeline._query_ids(source, line, 10, metadata)

        self.assertEqual(ids, [0, 2, 4])
        self.assertEqual(len(queried_paths), 3)
        self.assertEqual(metadata["adaptive_boundary_query_splits"], 1)

    def test_single_segment_500_falls_back_to_tolerance_padded_envelope(self):
        source = {
            "service_url": "https://example.test/MapServer/0",
            "arcgis_request_attempts": 1,
        }
        metadata = {"supports_query_distance": True}
        requests = []

        def fake_request(_url, params, **_kwargs):
            requests.append(params)
            if params.get("geometryType") != "esriGeometryEnvelope":
                raise RuntimeError("ArcGIS 500: Error performing query operation")
            return {"objectIds": [17, 23]}

        line = {"paths": [[[0.0, 45.0], [0.001, 45.0]]],
                "spatialReference": {"wkid": 4326}}
        with patch.object(parcel_pipeline, "_arcgis_request", side_effect=fake_request):
            ids = parcel_pipeline._query_ids(source, line, 10, metadata)

        self.assertEqual(ids, [17, 23])
        self.assertEqual(metadata["adaptive_envelope_fallbacks"], 1)
        fallback = requests[-1]
        self.assertEqual(fallback["spatialRel"], "esriSpatialRelIntersects")
        envelope = json.loads(fallback["geometry"])
        self.assertLess(envelope["ymin"], 45.0)
        self.assertGreater(envelope["ymax"], 45.0)

    def test_single_segment_temporary_403_falls_back_to_tolerance_padded_envelope(self):
        source = {
            "service_url": "https://example.test/MapServer/0",
            "arcgis_request_attempts": 1,
        }
        metadata = {"supports_query_distance": True}
        requests = []

        def fake_request(_url, params, **_kwargs):
            requests.append(params)
            if params.get("geometryType") != "esriGeometryEnvelope":
                raise RuntimeError("ArcGIS responded HTTP 403: Service unavailable")
            return {"objectIds": [19]}

        line = {"paths": [[[0.0, 45.0], [0.001, 45.0]]],
                "spatialReference": {"wkid": 4326}}
        with patch.object(parcel_pipeline, "_arcgis_request", side_effect=fake_request):
            ids = parcel_pipeline._query_ids(source, line, 10, metadata)

        self.assertEqual(ids, [19])
        self.assertEqual(metadata["adaptive_envelope_fallbacks"], 1)
        self.assertEqual(requests[-1]["geometryType"], "esriGeometryEnvelope")

    def test_envelope_candidates_are_filtered_against_the_exact_line(self):
        line = {"paths": [[[0.0, 0.0], [0.001, 0.0]]],
                "spatialReference": {"wkid": 4326}}
        near = {"type": "Feature", "properties": {"OBJECTID": 1}, "geometry": {
            "type": "Polygon", "coordinates": [[[0.0002, 0.00001], [0.0003, 0.00001],
                [0.0003, 0.00002], [0.0002, 0.00002], [0.0002, 0.00001]]]}}
        far = {"type": "Feature", "properties": {"OBJECTID": 2}, "geometry": {
            "type": "Polygon", "coordinates": [[[0.0002, 0.001], [0.0003, 0.001],
                [0.0003, 0.0011], [0.0002, 0.0011], [0.0002, 0.001]]]}}

        result = parcel_pipeline._arcgis_filter_features_to_line([near, far], line, 10)

        self.assertEqual([feature["properties"]["OBJECTID"] for feature in result], [1])


if __name__ == "__main__":
    unittest.main()

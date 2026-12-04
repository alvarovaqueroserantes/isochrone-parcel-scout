from io import BytesIO
import unittest
import xml.etree.ElementTree as ET
from urllib.error import HTTPError
from unittest.mock import patch

from parcel_pipeline import (
    FES_NS,
    GML_NS,
    WFS_NS,
    _close_polygon_rings,
    _geometry_near_line,
    _line_segment_grid,
    _line_geometry,
    _wfs_feature_page,
    _wfs_fes_request,
    _wfs_matched_count,
    _wfs_page_total,
    _wfs_request,
    _wfs_segment_bbox_cql,
)


class WfsAdaptivePagingTests(unittest.TestCase):
    def test_http_error_includes_provider_detail_without_retrying_bad_request(self):
        bad_request = HTTPError(
            "https://example.test/wfs", 400, "bad request", {},
            BytesIO(b"<ExceptionText>Unsupported CRS: EPSG:3765</ExceptionText>"),
        )
        source = {"service_url": "https://example.test/wfs", "request_method": "GET"}
        with patch("parcel_pipeline.urlopen", side_effect=bad_request) as request:
            with self.assertRaisesRegex(RuntimeError, "Unsupported CRS: EPSG:3765"):
                _wfs_request(source, {"service": "WFS"}, expect_json=False)
        self.assertEqual(request.call_count, 1)

    def test_unclosed_isochrone_rings_are_closed_before_spatial_queries(self):
        line = _line_geometry({
            "type": "Polygon",
            "coordinates": [[[4.0, 52.0], [4.1, 52.0], [4.1, 52.1], [4.0, 52.1]]],
        })
        self.assertEqual(line["paths"][0][0], line["paths"][0][-1])
        self.assertEqual(len(line["paths"][0]), 5)

    def test_segment_bbox_candidates_are_expanded_and_or_combined(self):
        line = {"paths": [[[0.0, 0.0], [0.001, 0.0], [0.001, 0.001]]]}
        cql = _wfs_segment_bbox_cql(line, 10, "geom")
        self.assertEqual(cql.count("BBOX(geom,"), 2)
        self.assertIn(" OR ", cql)
        self.assertIn("0.00009073", cql)
        self.assertIn("'EPSG:4326'", cql)

    def test_local_predicate_keeps_polygons_crossed_by_line_and_closes_rings(self):
        line = {"paths": [[[0.0005, -0.001], [0.0005, 0.001]]]}
        grid, reference_lat = _line_segment_grid(line, 10)
        geometry = _close_polygon_rings({
            "type": "Polygon",
            "coordinates": [[[-0.001, -0.0005], [0.002, -0.0005],
                             [0.002, 0.0005], [-0.001, 0.0005]]],
        })
        self.assertEqual(geometry["coordinates"][0][0], geometry["coordinates"][0][-1])
        self.assertTrue(_geometry_near_line(geometry, grid, reference_lat, 10))

    def test_local_predicate_rejects_bbox_false_positive(self):
        line = {"paths": [[[0.0, 0.0], [0.001, 0.0]]]}
        grid, reference_lat = _line_segment_grid(line, 10)
        geometry = _close_polygon_rings({
            "type": "Polygon",
            "coordinates": [[[0.00045, 0.0002], [0.00055, 0.0002],
                             [0.00055, 0.0003], [0.00045, 0.0003]]],
        })
        self.assertFalse(_geometry_near_line(geometry, grid, reference_lat, 10))

    def test_unknown_page_total_uses_the_prior_hits_count(self):
        self.assertEqual(_wfs_page_total({"totalFeatures": "unknown"}, 321), 321)

    def test_numeric_page_total_is_preserved(self):
        self.assertEqual(_wfs_page_total({"totalFeatures": "321"}, 321), 321)

    def test_retries_transient_large_page_as_adjacent_smaller_pages(self):
        calls = []

        def request(_source, params, expect_json):
            self.assertTrue(expect_json)
            count = params["count"]
            offset = params["startIndex"]
            calls.append((offset, count))
            if count > 64:
                raise RuntimeError("The WFS source responded HTTP 504.")
            return {
                "type": "FeatureCollection",
                "totalFeatures": 128,
                "features": [{"id": index} for index in range(offset, offset + count)],
            }

        with patch("parcel_pipeline._wfs_request", side_effect=request):
            page = _wfs_feature_page(
                {"dataset": "parcels", "query_fields": [], "adaptive_page_split_min_size": 32},
                "DWITHIN(geom, ...)",
                0,
                128,
                {"geometry_field": "geom"},
            )

        self.assertEqual(len(page["features"]), 128)
        self.assertEqual([feature["id"] for feature in page["features"]], list(range(128)))
        self.assertEqual(page["totalFeatures"], 128)
        self.assertIn((0, 64), calls)
        self.assertIn((64, 64), calls)

    def test_fes_request_uses_wfs_2_filter_and_epsg_axis_order(self):
        source = {
            "dataset": "kadastralekaart:Perceel",
            "wfs_filter_mode": "fes_xml",
            "query_fields": ["parcel_id"],
        }
        line = {"paths": [[[4.9, 52.3], [5.0, 52.4]]], "spatialReference": {"wkid": 4326}}
        payload = _wfs_fes_request(source, line, 10, {"geometry_field": "geom"},
                                   result_type="hits")
        root = ET.fromstring(payload)
        query = root.find(f"{{{WFS_NS}}}Query")
        self.assertEqual(root.attrib["resultType"], "hits")
        self.assertEqual(query.attrib["typeNames"], "kadastralekaart:Perceel")
        self.assertEqual(query.attrib["srsName"], "EPSG:4326")
        self.assertEqual([node.text for node in query.findall(f"{{{WFS_NS}}}PropertyName")],
                         ["geom", "parcel_id"])
        dwithin = query.find(f".//{{{FES_NS}}}DWithin")
        self.assertEqual(dwithin.find(f"{{{FES_NS}}}ValueReference").text, "geom")
        self.assertEqual(dwithin.find(f".//{{{GML_NS}}}posList").text,
                         "52.30000000 4.90000000 52.40000000 5.00000000")
        self.assertEqual(dwithin.find(f"{{{FES_NS}}}Distance").text, "10")

    def test_fes_hits_request_is_used_for_configured_wfs_source(self):
        source = {"dataset": "parcels", "wfs_filter_mode": "fes_xml", "query_fields": []}
        line = {"paths": [[[6.1, 49.6], [6.2, 49.7]]]}
        metadata = {"geometry_field": "geometry"}
        response = ET.Element("{http://www.opengis.net/wfs/2.0}FeatureCollection",
                              {"numberMatched": "68"})
        with patch("parcel_pipeline._wfs_request", return_value=response) as request:
            self.assertEqual(_wfs_matched_count(source, None, line, 10, metadata), 68)
        payload, expect_json = request.call_args.args[1], request.call_args.kwargs["expect_json"]
        self.assertIsInstance(payload, bytes)
        self.assertFalse(expect_json)
        self.assertEqual(ET.fromstring(payload).attrib["resultType"], "hits")

    def test_fes_can_preserve_server_feature_ids_without_property_projection(self):
        source = {
            "dataset": "kadastralekaart:Perceel",
            "query_fields": [],
            "fes_include_property_names": False,
        }
        line = {"paths": [[[4.7, 52.3], [4.8, 52.4]]]}
        root = ET.fromstring(_wfs_fes_request(source, line, 10, {"geometry_field": "geom"}, count=2))
        query = root.find(f"{{{WFS_NS}}}Query")
        self.assertEqual(query.findall(f"{{{WFS_NS}}}PropertyName"), [])

    def test_fes_feature_page_carries_offset_and_count_in_xml(self):
        source = {"dataset": "parcels", "wfs_filter_mode": "fes_xml", "query_fields": ["ref"]}
        line = {"paths": [[[6.1, 49.6], [6.2, 49.7]]]}
        metadata = {"geometry_field": "geometry"}
        expected = {"type": "FeatureCollection", "totalFeatures": 68,
                    "features": [{"id": "parcel-3", "properties": {}, "geometry": None}]}
        with patch("parcel_pipeline._wfs_request", return_value=expected) as request:
            page = _wfs_feature_page(source, None, 2, 2, metadata, line, 10)
        self.assertEqual(page, expected)
        payload = request.call_args.args[1]
        root = ET.fromstring(payload)
        self.assertEqual(root.attrib["count"], "2")
        self.assertEqual(root.attrib["startIndex"], "2")
        self.assertEqual(request.call_args.kwargs["expect_json"], True)

    def test_splits_a_successful_but_clipped_page(self):
        calls = []

        def request(_source, params, expect_json):
            self.assertTrue(expect_json)
            offset, count = params["startIndex"], params["count"]
            calls.append((offset, count))
            returned = min(count, 64)
            return {
                "type": "FeatureCollection",
                "totalFeatures": 128,
                "features": [{"id": index} for index in range(offset, offset + returned)],
            }

        with patch("parcel_pipeline._wfs_request", side_effect=request):
            page = _wfs_feature_page(
                {"dataset": "parcels", "query_fields": [], "adaptive_page_split_min_size": 32},
                "DWITHIN(geom, ...)",
                0,
                128,
                {"geometry_field": "geom"},
            )

        self.assertEqual([feature["id"] for feature in page["features"]], list(range(128)))
        self.assertIn((0, 64), calls)
        self.assertIn((64, 64), calls)


if __name__ == "__main__":
    unittest.main()

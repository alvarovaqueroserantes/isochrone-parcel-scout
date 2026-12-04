import unittest
import xml.etree.ElementTree as ET
from io import BytesIO
from unittest.mock import patch

import parcel_pipeline


GML_PAGE = b'''<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0"
 xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:ms="http://mapserver.gis.umn.edu/mapserver"
 numberMatched="unknown" numberReturned="1" next="https://example.test/?STARTINDEX=1">
 <wfs:member><ms:dzialki gml:id="dzialki.0001.12">
  <ms:geom><gml:MultiSurface srsName="urn:ogc:def:crs:EPSG::2180">
   <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing>
    <gml:posList srsDimension="2">500000 400000 500010 400000 500010 400010 500000 400010 500000 400000</gml:posList>
   </gml:LinearRing></gml:exterior><gml:interior><gml:LinearRing>
    <gml:posList srsDimension="2">500002 400002 500003 400002 500003 400003 500002 400003 500002 400002</gml:posList>
   </gml:LinearRing></gml:interior></gml:Polygon></gml:surfaceMember>
   <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing>
    <gml:posList srsDimension="2">500020 400020 500030 400020 500030 400030 500020 400030 500020 400020</gml:posList>
   </gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
  </gml:MultiSurface></ms:geom>
  <ms:ID_DZIALKI>0001.12</ms:ID_DZIALKI><ms:OWNER>must not persist</ms:OWNER>
 </ms:dzialki></wfs:member>
</wfs:FeatureCollection>'''


class WfsGmlTests(unittest.TestCase):
    source = {
        "service_url": "https://example.test/wfs",
        "feature_type": "ms:dzialki",
        "dataset": "cadastral parcels",
        "geometry_field": "geom",
        "source_id_field": "ID_DZIALKI",
        "query_fields": ["ID_DZIALKI"],
        "wfs_filter_mode": "projected_bbox_local",
        "wfs_bbox_crs": "EPSG:2180",
        "wfs_response_crs": "EPSG:2180",
        "wfs_output_format": "text/xml; subtype=gml/3.2.1",
        "wfs_response_mode": "gml",
        "wfs_total_unknown": True,
        "wfs_only_allowlisted_properties": True,
    }
    line = {"paths": [[[20.9, 52.1], [20.91, 52.11]]], "spatialReference": {"wkid": 4326}}

    def test_gml_surface_collection_becomes_allowlisted_multipolygon(self):
        page = parcel_pipeline._wfs_gml_feature_collection(self.source, ET.fromstring(GML_PAGE))
        finalized = parcel_pipeline._wfs_finalize_feature_page(self.source, page)
        feature = finalized["features"][0]
        self.assertEqual(feature["geometry"]["type"], "MultiPolygon")
        self.assertEqual(len(feature["geometry"]["coordinates"]), 2)
        self.assertEqual(len(feature["geometry"]["coordinates"][0]), 2)  # exterior + hole
        self.assertEqual(feature["properties"], {"ID_DZIALKI": "0001.12"})
        self.assertTrue(finalized["hasMore"])
        self.assertEqual(finalized["totalFeatures"], "unknown")

    def test_provider_can_allow_zero_returned_count_when_feature_is_present(self):
        source = {**self.source, "wfs_allow_zero_returned_with_features": True}
        page_xml = GML_PAGE.replace(b'numberReturned="1"', b'numberReturned="0"')
        page = parcel_pipeline._wfs_gml_feature_collection(source, ET.fromstring(page_xml))
        self.assertEqual(len(page["features"]), 1)
        self.assertEqual(page["serverReturnedCount"], "0")

    def test_zero_returned_count_with_feature_fails_without_provider_opt_in(self):
        page_xml = GML_PAGE.replace(b'numberReturned="1"', b'numberReturned="0"')
        with self.assertRaisesRegex(RuntimeError, "reported 0 features returned but could be parsed"):
            parcel_pipeline._wfs_gml_feature_collection(self.source, ET.fromstring(page_xml))

    def test_gml_axis_order_yx_is_normalized_to_geojson_xy(self):
        source = {**self.source, "wfs_gml_axis_order": "yx"}
        page = parcel_pipeline._wfs_gml_feature_collection(source, ET.fromstring(GML_PAGE))
        first_coordinate = page["features"][0]["geometry"]["coordinates"][0][0][0]
        self.assertEqual(first_coordinate, [400000.0, 500000.0])

    def test_gml_page_requests_native_crs_and_wfs_offset(self):
        with patch.object(parcel_pipeline, "_wfs_request", return_value=ET.fromstring(GML_PAGE)) as request:
            page = parcel_pipeline._wfs_feature_page(
                self.source, None, 500, 500, {"geometry_field": "geom"}, self.line, 10)
        params = request.call_args.args[1]
        self.assertFalse(request.call_args.kwargs["expect_json"])
        self.assertEqual(params["outputFormat"], "text/xml; subtype=gml/3.2.1")
        self.assertEqual(params["startIndex"], 500)
        self.assertEqual(params["count"], 500)
        self.assertEqual(params["srsName"], "EPSG:2180")
        self.assertIn("bbox", params)
        self.assertTrue(page["hasMore"])

    def test_gml_return_count_mismatch_retries_the_same_page_before_failing(self):
        source = {**self.source, "wfs_feature_validation_attempts": 2,
                  "wfs_validation_retry_base_seconds": 0}
        short_response = ET.fromstring(GML_PAGE.replace(b'numberReturned="1"', b'numberReturned="2"'))
        valid_response = ET.fromstring(GML_PAGE)
        with patch.object(parcel_pipeline, "_wfs_projected_bbox", return_value="1,2,3,4"), \
                patch.object(parcel_pipeline, "_wfs_request",
                             side_effect=[short_response, valid_response]) as request, \
                patch.object(parcel_pipeline.time, "sleep"):
            page = parcel_pipeline._wfs_feature_page(
                source, None, 0, 100, {"geometry_field": "geom"}, self.line, 10)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(len(page["features"]), 1)
        self.assertEqual(page["serverReturnedCount"], "1")

    def test_provider_can_require_default_gml_output_without_output_format_parameter(self):
        source = {**self.source, "wfs_omit_output_format": True}
        with patch.object(parcel_pipeline, "_wfs_request", return_value=ET.fromstring(GML_PAGE)) as request:
            parcel_pipeline._wfs_feature_page(
                source, None, 0, 100, {"geometry_field": "geom"}, self.line, 10)
        params = request.call_args.args[1]
        self.assertNotIn("outputFormat", params)
        self.assertFalse(request.call_args.kwargs["expect_json"])

    def test_unknown_hit_count_skips_unsupported_hits_request(self):
        with patch.object(parcel_pipeline, "_wfs_request") as request:
            count = parcel_pipeline._wfs_matched_count(self.source, None, self.line, 10, {})
        self.assertIsNone(count)
        request.assert_not_called()

    def test_unknown_total_pages_continue_split_or_finish(self):
        self.assertEqual(parcel_pipeline._wfs_unknown_count_page_state(
            {"features": [{"id": 1}, {"id": 2}], "hasMore": True}, 2), "next")
        self.assertEqual(parcel_pipeline._wfs_unknown_count_page_state(
            {"features": [{"id": 1}, {"id": 2}], "hasMore": False}, 2), "split")
        self.assertEqual(parcel_pipeline._wfs_unknown_count_page_state(
            {"features": [{"id": 1}], "hasMore": False}, 2), "done")

    def test_wfs_request_retries_connection_reset(self):
        response = BytesIO(GML_PAGE)
        with patch.object(parcel_pipeline, "urlopen",
                          side_effect=[ConnectionResetError("temporary reset"), response]), \
                patch.object(parcel_pipeline.time, "sleep") as sleep:
            root = parcel_pipeline._wfs_request(
                self.source, {"service": "WFS", "request": "GetFeature"}, expect_json=False)
        self.assertEqual(root.tag.rsplit("}", 1)[-1], "FeatureCollection")
        self.assertEqual(sleep.call_args_list[0].args, (1,))
        self.assertEqual(sleep.call_args_list[1].args, (0.1,))

    def test_wfs_request_uses_source_timeout_and_attempt_limit(self):
        source = {**self.source, "wfs_request_timeout_seconds": 7,
                  "wfs_request_attempts": 2, "wfs_retry_base_seconds": 0,
                  "wfs_min_request_interval_seconds": 0}
        with patch.object(parcel_pipeline, "urlopen", side_effect=TimeoutError("slow")) as request, \
                patch.object(parcel_pipeline.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts"):
                parcel_pipeline._wfs_request(
                    source, {"service": "WFS", "request": "GetFeature"}, expect_json=False)
        self.assertEqual([call.kwargs["timeout"] for call in request.call_args_list], [7, 7])


if __name__ == "__main__":
    unittest.main()

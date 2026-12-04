import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
AIRPORTS = json.loads((ROOT / "data" / "airports.json").read_text(encoding="utf-8"))
ORIGINS = json.loads((ROOT / "data" / "airport-routing-origins.json").read_text(encoding="utf-8"))["origins"]
SOURCES = json.loads((ROOT / "data" / "parcel-source-adapters.json").read_text(encoding="utf-8"))["active_sources"]
PROJECTS = json.loads((ROOT / "data" / "projects.json").read_text(encoding="utf-8"))
ORIGIN_VALIDATION = json.loads(
    (ROOT / "data" / "airport-routing-origin-validation.json").read_text(encoding="utf-8")
)["checks"]


class HongKongParcelSourceTests(unittest.TestCase):
    def test_hkg_has_terminal_parking_origin_and_public_lot_adapter(self):
        airport = next(item for item in AIRPORTS if item["id"] == "HKG")
        origin = next(item for item in ORIGINS if item["airport_id"] == "HKG")
        source = next(item for item in SOURCES if item["id"] == "hk-landsd-lot-wfs")

        self.assertEqual("Hong Kong", airport["country"])
        self.assertEqual("terminal_parking_access", origin["type"])
        self.assertTrue(origin["routing_enabled"])
        self.assertLess(origin["routing_snap_m"], 25)
        self.assertEqual("OGC WFS 2.0", source["service_type"])
        self.assertEqual("csdi:Lot", source["feature_type"])
        self.assertEqual("GET", source["request_method"])
        self.assertEqual(["HKG"], source["airport_ids"])
        self.assertEqual("EPSG:2326 (Hong Kong 1980 Grid System; metres).", source["source_crs"])

    def test_hong_kong_adapter_requests_only_non_owner_lot_fields(self):
        source = next(item for item in SOURCES if item["id"] == "hk-landsd-lot-wfs")

        self.assertFalse(source["owner_fields_requested"])
        self.assertTrue(source["wfs_only_allowlisted_properties"])
        self.assertEqual({"OBJECTID", "LotID", "LotCSUID", "Shape_Area"}, set(source["query_fields"]))
        self.assertEqual("Shape_Area", source["area_field"])
        self.assertEqual("projected_bbox_local", source["wfs_filter_mode"])
        self.assertEqual("yx", source["wfs_bbox_axis_order"])
        self.assertEqual(1_000_000, source["wfs_bbox_max_area_m2"])
        self.assertIn("not a claim", source["jurisdiction_coverage"])
        self.assertIn("commercial", source["license_status"])


class WesternSydneyParcelSourceTests(unittest.TestCase):
    def test_wsi_project_origin_and_nsw_parcel_source_are_connected(self):
        airport = next(item for item in PROJECTS if item["id"] == "WSI")
        origin = next(item for item in ORIGINS if item["airport_id"] == "WSI")
        validation = next(item for item in ORIGIN_VALIDATION if item["airport_id"] == "WSI")
        source = next(item for item in SOURCES if item["id"] == "au-nsw-cadastre")

        self.assertEqual("construction", airport["status"])
        self.assertEqual("terminal_access_road", origin["type"])
        self.assertTrue(validation["routing_candidate_valid"])
        self.assertLessEqual(validation["snap_distance_m"], 10)
        self.assertIn("WSI", source["airport_ids"])
        self.assertTrue(source["service_url"].endswith("NSW_Cadastre/MapServer/9"))


if __name__ == "__main__":
    unittest.main()

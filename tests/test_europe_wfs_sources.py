import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
AIRPORTS = json.loads((ROOT / "data" / "airports.json").read_text(encoding="utf-8"))
ORIGINS = json.loads((ROOT / "data" / "airport-routing-origins.json").read_text(encoding="utf-8"))["origins"]
SOURCES = json.loads((ROOT / "data" / "parcel-source-adapters.json").read_text(encoding="utf-8"))["active_sources"]


class EuropeanParcelSourceTests(unittest.TestCase):
    def test_new_airports_have_car_origins_and_national_source(self):
        expected = {"LJU", "ZAG", "SPU", "DBV", "ZAD", "PUY", "BRU",
                    "BGO", "OSL", "SVG", "TOS", "TRD"}
        airport_ids = {airport["id"] for airport in AIRPORTS}
        origins_by_id = {origin["airport_id"]: origin for origin in ORIGINS}
        sources_by_id = {source["id"]: source for source in SOURCES}

        self.assertTrue(expected <= airport_ids)
        self.assertTrue(expected <= origins_by_id.keys())
        self.assertEqual(
            {"ZAG", "SPU", "DBV", "ZAD", "PUY"},
            set(sources_by_id["hr-dgu-inspire-cadastral-parcels-wfs"]["airport_ids"]),
        )
        self.assertEqual(["LJU"], sources_by_id["si-gurs-kn-parcele-wfs"]["airport_ids"])
        self.assertEqual(["BRU"], sources_by_id["be-fps-finance-inspire-cadastral-parcels-wfs"]["airport_ids"])
        self.assertEqual(
            ["BGO", "OSL", "SVG", "TOS", "TRD"],
            sources_by_id["no-kartverket-eiendomskart-teig-wfs"]["airport_ids"],
        )

    def test_new_sources_only_store_allowlisted_non_owner_fields(self):
        sources_by_id = {source["id"]: source for source in SOURCES}
        for source_id in (
            "si-gurs-kn-parcele-wfs",
            "hr-dgu-inspire-cadastral-parcels-wfs",
            "no-kartverket-eiendomskart-teig-wfs",
        ):
            source = sources_by_id[source_id]
            self.assertEqual("active_local_pilot", source["status"])
            self.assertEqual("projected_bbox_local", source["wfs_filter_mode"])
            self.assertTrue(source["wfs_only_allowlisted_properties"])
            self.assertFalse(source["owner_fields_requested"])
            self.assertTrue(source["query_fields"])
        belgium = sources_by_id["be-fps-finance-inspire-cadastral-parcels-wfs"]
        self.assertEqual("active_local_pilot", belgium["status"])
        self.assertEqual("ArcGIS MapServer", belgium["service_type"])
        self.assertEqual("OBJECTID", belgium["object_id_field"])
        self.assertEqual("nationalCadastralRef", belgium["source_id_field"])
        self.assertIn("IFCID", belgium["query_fields"])
        self.assertFalse(belgium["owner_fields_requested"])
        norway = sources_by_id["no-kartverket-eiendomskart-teig-wfs"]
        self.assertEqual("GET", norway["request_method"])
        self.assertEqual("app:Teig", norway["feature_type"])
        self.assertEqual("område", norway["geometry_field"])
        self.assertEqual("uuidTeig", norway["source_id_field"])
        self.assertTrue(norway["wfs_omit_output_format"])
        self.assertEqual("yx", norway["wfs_gml_axis_order"])
        self.assertIn("CC BY 4.0", norway["license_status"])


if __name__ == "__main__":
    unittest.main()

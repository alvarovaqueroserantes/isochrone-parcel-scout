import unittest

import parcel_pipeline


class MassGISSourceTests(unittest.TestCase):
    def test_boston_adapter_has_open_license_and_allowlisted_address_fields(self):
        source = next(
            item for item in parcel_pipeline.load_adapters()["active_sources"]
            if item["id"] == "us-massgis-property-tax-parcels"
        )
        self.assertEqual(source["airport_ids"], ["BOS"])
        self.assertIn("commercial reuse permitted", source["license_status"].lower())
        self.assertIn("SITE_ADDR", source["query_fields"])
        self.assertIn("CITY", source["query_fields"])
        self.assertIn("ZIP", source["query_fields"])
        self.assertNotIn("OWNER1", source["query_fields"])
        self.assertNotIn("OWN_ADDR", source["query_fields"])


if __name__ == "__main__":
    unittest.main()

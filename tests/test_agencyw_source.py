import unittest

import parcel_pipeline


class AgencyWSourceTests(unittest.TestCase):
    def test_cityz_adapter_is_explicitly_partial_and_excludes_personal_fields(self):
        source = next(
            item for item in parcel_pipeline.load_adapters()["active_sources"]
            if item["id"] == "ph-agencyw-assessed-land-parcels"
        )
        self.assertEqual(source["airport_ids"], ["MNL"])
        self.assertTrue(source["service_url"].endswith("/MapServer/2"))
        self.assertIn("partial", source["jurisdiction_coverage"].lower())
        self.assertIn("not a complete", source["jurisdiction_coverage"].lower())
        self.assertIn("No reuse license stated", source["license_status"])
        self.assertNotIn("address", source["query_fields"])
        self.assertNotIn("name", source["query_fields"])
        self.assertNotIn("rep_by", source["query_fields"])


if __name__ == "__main__":
    unittest.main()

import unittest

from pyproj import Transformer

from parcel_pipeline import _source_parcel_key, _transform_geojson_geometry


class GeoJsonSnapshotSourceTests(unittest.TestCase):
    def test_composite_key_survives_crs_normalization_and_distinguishes_geometry(self):
        to_source = Transformer.from_crs("EPSG:4326", "EPSG:6674", always_xy=True)
        x, y = to_source.transform(135.25, 34.43)
        source = {
            "source_key_fields": ["admin", "parcel"],
            "source_key_use_geometry_hash": True,
        }
        feature = {
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[x, y], [x + 1, y], [x + 1, y + 1], [x, y]]],
            },
        }
        properties = {"admin": "27228", "parcel": "1"}
        key = _source_parcel_key(source, properties, feature)
        normalized_geometry = _transform_geojson_geometry(feature["geometry"], "EPSG:6674")
        normalized_feature = {"id": key, "geometry": normalized_geometry}

        self.assertEqual(key, _source_parcel_key(source, properties, normalized_feature))
        self.assertNotEqual(
            key,
            _source_parcel_key(
                source,
                properties,
                {
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[[x + 2, y], [x + 3, y], [x + 3, y + 1], [x + 2, y]]],
                    },
                },
            ),
        )
        lon, lat = normalized_geometry["coordinates"][0][0]
        self.assertAlmostEqual(lon, 135.25, places=6)
        self.assertAlmostEqual(lat, 34.43, places=6)


if __name__ == "__main__":
    unittest.main()

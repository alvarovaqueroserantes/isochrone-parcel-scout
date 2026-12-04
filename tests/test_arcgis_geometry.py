import unittest

from parcel_pipeline import (
    _add_unique_keys,
    _arcgis_feature_chunk_size,
    _arcgis_query_chunk_vertices,
    _arcgis_polygon_to_geojson,
    geometry_area_ha,
)


def closed_ring(x1, y1, x2, y2, clockwise=False):
    points = [[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]
    return points if clockwise else list(reversed(points))


class ArcGISPolygonConversionTests(unittest.TestCase):
    def test_single_ring_becomes_valid_polygon(self):
        geometry = _arcgis_polygon_to_geojson({
            "rings": [closed_ring(-123.2, 49.1, -123.1, 49.2, clockwise=True)],
            "spatialReference": {"wkid": 4326},
        })

        self.assertEqual(geometry["type"], "Polygon")
        self.assertEqual(len(geometry["coordinates"]), 1)
        self.assertGreater(geometry_area_ha(geometry), 0)

    def test_holes_islands_and_disjoint_shells_are_grouped(self):
        geometry = _arcgis_polygon_to_geojson({
            "rings": [
                closed_ring(0, 0, 20, 20, clockwise=True),
                closed_ring(4, 4, 16, 16),
                closed_ring(8, 8, 12, 12, clockwise=True),
                closed_ring(30, 30, 35, 35, clockwise=True),
            ],
            "spatialReference": {"wkid": 4326},
        })

        self.assertEqual(geometry["type"], "MultiPolygon")
        self.assertEqual(len(geometry["coordinates"]), 3)
        self.assertEqual(len(geometry["coordinates"][0]), 2)
        self.assertEqual(len(geometry["coordinates"][1]), 1)
        self.assertEqual(len(geometry["coordinates"][2]), 1)
        self.assertGreater(geometry_area_ha(geometry), 0)

    def test_projected_coordinates_are_rejected_when_out_sr_was_ignored(self):
        with self.assertRaisesRegex(RuntimeError, "outside EPSG:4326"):
            _arcgis_polygon_to_geojson({
                "rings": [[[400000, 500000], [400001, 500000], [400001, 500001],
                           [400000, 500001], [400000, 500000]]],
                "spatialReference": {"wkid": 3005},
            })


class ParcelChunkDeduplicationTests(unittest.TestCase):
    def test_overlapping_arcgis_chunks_count_each_parcel_contour_once(self):
        seen = set()

        self.assertEqual(_add_unique_keys(seen, {"pid-1", "pid-2"}), {"pid-1", "pid-2"})
        self.assertEqual(_add_unique_keys(seen, {"pid-2", "pid-3"}), {"pid-3"})
        self.assertEqual(seen, {"pid-1", "pid-2", "pid-3"})

    def test_arcgis_fetch_chunks_follow_server_limit_and_local_cap(self):
        self.assertEqual(_arcgis_feature_chunk_size({"max_record_count": 4000}), 1000)
        self.assertEqual(_arcgis_feature_chunk_size({"max_record_count": 800}), 800)
        self.assertEqual(_arcgis_feature_chunk_size({"max_record_count": 100}), 100)
        self.assertEqual(_arcgis_feature_chunk_size({"max_record_count": None}), 200)
        self.assertEqual(_arcgis_feature_chunk_size({"max_record_count": 2000}, {"arcgis_feature_chunk_size": 100}), 100)
        self.assertEqual(_arcgis_feature_chunk_size({"max_record_count": 80}, {"arcgis_feature_chunk_size": 100}), 80)

    def test_arcgis_boundary_chunk_size_can_be_lowered_per_source(self):
        self.assertEqual(_arcgis_query_chunk_vertices({}), 150)
        self.assertEqual(_arcgis_query_chunk_vertices({"line_query_chunk_vertices": 75}), 75)
        self.assertEqual(_arcgis_query_chunk_vertices({"line_query_chunk_vertices": 500}), 150)
        self.assertEqual(_arcgis_query_chunk_vertices({"line_query_chunk_vertices": "invalid"}), 150)


if __name__ == "__main__":
    unittest.main()

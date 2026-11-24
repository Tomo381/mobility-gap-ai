import unittest

from simulation.impact import evaluate_route


CONFIG = {
    "route_buffer_m": 400,
    "demand_frequency_penalty": 1.1,
    "vehicle_capacity": 15,
    "speed_kmh": 25.0,
    "dwell_minutes": 3,
    "assumed_daily_ride_rate": 0.04
}


def make_feature(lat, lon, elderly=100, gap_level=4):
    return {
        "type": "Feature",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                [lon - 0.002, lat - 0.002],
                [lon + 0.002, lat - 0.002],
                [lon + 0.002, lat + 0.002],
                [lon - 0.002, lat + 0.002],
                [lon - 0.002, lat - 0.002]
            ]]
        },
        "properties": {
            "mesh_code": "test",
            "elderly": elderly,
            "d_bus": 1200,
            "d_station": 3000,
            "bus_penalty": 3.0,
            "station_penalty": 3.75,
            "gap_score": elderly * 3.0 * 3.75,
            "gap_level": gap_level,
            "is_shopping_desert": False,
            "is_medical_desert": False,
            "d_supermarket": 200,
            "d_med": 300
        }
    }


class ImpactTests(unittest.TestCase):
    def test_distant_route_has_no_effect(self):
        features = [make_feature(35.0, 137.0)]
        result = evaluate_route(features, [[35.5, 137.5], [35.5, 137.6]], CONFIG)
        self.assertEqual(result["mgs_reduction"], 0.0)
        self.assertEqual(result["covered_meshes"], 0)
        self.assertEqual(result["vehicles_required"], 0)

    def test_route_through_mesh_reduces_mgs(self):
        features = [make_feature(35.0, 137.0)]
        result = evaluate_route(features, [[35.0, 136.99], [35.0, 137.01]], CONFIG)
        self.assertGreater(result["mgs_reduction"], 0.0)
        self.assertEqual(result["covered_meshes"], 1)
        self.assertEqual(result["covered_elderly"], 100)
        self.assertEqual(result["improved_meshes"], 1)
        self.assertGreater(result["vehicles_required"], 0)

    def test_higher_capacity_reduces_vehicle_count(self):
        features = [make_feature(35.0, 137.0, elderly=1000)]
        coords = [[35.0, 136.99], [35.0, 137.01]]
        small = evaluate_route(features, coords, dict(CONFIG, vehicle_capacity=10))
        large = evaluate_route(features, coords, dict(CONFIG, vehicle_capacity=40))
        self.assertGreater(small["vehicles_required"], large["vehicles_required"])


if __name__ == "__main__":
    unittest.main()

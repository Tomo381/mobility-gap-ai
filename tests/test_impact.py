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

    def test_uncovered_rounded_gap_score_not_falsely_improved(self):
        feat = make_feature(35.0, 137.0, elderly=100)
        feat["properties"]["bus_penalty"] = 1.0005
        feat["properties"]["station_penalty"] = 1.0
        feat["properties"]["gap_score"] = 100.1  # round(100 * 1.0005 * 1.0, 1)
        result = evaluate_route([feat], [[35.5, 137.5], [35.5, 137.6]], CONFIG)
        self.assertEqual(result["covered_meshes"], 0)
        self.assertEqual(result["improved_meshes"], 0)
        self.assertEqual(result["mgs_reduction"], 0.0)

    def test_covered_shopping_and_medical_desert_counted(self):
        feat = make_feature(35.0, 137.0, elderly=80)
        feat["properties"]["is_shopping_desert"] = True
        feat["properties"]["d_supermarket"] = 2500
        feat["properties"]["is_medical_desert"] = True
        feat["properties"]["d_med"] = 3200
        result = evaluate_route([feat], [[35.0, 136.99], [35.0, 137.01]], CONFIG)
        self.assertEqual(result["shopping_relieved_meshes"], 1)
        self.assertEqual(result["medical_relieved_meshes"], 1)

    def test_better_existing_bus_penalty_not_degraded_or_counted_improved(self):
        feat = make_feature(35.0, 137.0, elderly=100)
        feat["properties"]["bus_penalty"] = 0.2
        feat["properties"]["station_penalty"] = 1.0
        feat["properties"]["gap_score"] = 20.0
        # Route passes ~222m north of mesh center -> candidate penalty ~(222/400)*1.1 = 0.61 > 0.2
        result = evaluate_route([feat], [[35.002, 136.99], [35.002, 137.01]], CONFIG)
        self.assertEqual(result["covered_meshes"], 1)
        self.assertEqual(result["improved_meshes"], 0)
        self.assertEqual(result["mgs_reduction"], 0.0)

    def test_evaluate_route_multi_route_union(self):
        f1 = make_feature(35.0, 137.0, elderly=100)
        f2 = make_feature(35.2, 137.2, elderly=120)
        r1 = [[35.0, 136.99], [35.0, 137.01]]
        r2 = [[35.2, 137.19], [35.2, 137.21]]
        result = evaluate_route([f1, f2], r1, CONFIG, routes=[r1, r2])
        self.assertEqual(result["route_count"], 2)
        self.assertEqual(result["covered_meshes"], 2)
        self.assertEqual(result["covered_elderly"], 220)
        self.assertGreater(result["mgs_reduction"], 0.0)


if __name__ == "__main__":
    unittest.main()

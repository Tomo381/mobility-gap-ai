import json
import unittest
from unittest.mock import patch

from simulation.advice import generate_advice
from simulation.candidates import auto_anchors, build_candidates, filter_features_by_bbox, snap_anchor
from simulation.geometry import haversine_m, min_distance_to_route
from simulation.optimizer import HAS_ORTOOLS, propose_route
from simulation.routing import build_road_geometry, build_road_matrix
from tests.test_impact import CONFIG, make_feature


class SimulationPipelineTests(unittest.TestCase):
    def test_geometry_distance_sanity(self):
        self.assertAlmostEqual(haversine_m(35.0, 137.0, 35.0, 137.0), 0.0, places=5)
        dist = min_distance_to_route((35.0, 137.0), [[35.0, 136.99], [35.0, 137.01]])
        self.assertLess(dist, 5.0)

    def test_build_candidates_filters_and_aggregates(self):
        low = make_feature(35.00, 137.00, elderly=200, gap_level=2)
        high1 = make_feature(35.10, 137.50, elderly=120, gap_level=4)
        high2 = make_feature(35.12, 137.52, elderly=60, gap_level=5)
        feats = filter_features_by_bbox([low, high1, high2], [35.05, 137.40, 35.20, 137.60])
        self.assertEqual(len(feats), 2)
        candidates = build_candidates(feats, {"candidate_min_gap_level": 3, "candidate_grid_deg": 0.01, "max_candidates": 10})
        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0]["elderly"], 120)

    def test_snap_anchor_and_auto_anchors(self):
        pois = [
            {"name": "東栄駅", "kind": "駅", "lat": 35.08, "lon": 137.70},
            {"name": "山間スーパー", "kind": "スーパーマーケット", "lat": 35.09, "lon": 137.68},
        ]
        snapped = snap_anchor({"lat": 35.0805, "lon": 137.7005}, pois, {"anchor_snap_radius_m": 1500})
        self.assertTrue(snapped["snapped"])
        self.assertEqual(snapped["name"], "東栄駅")

        candidates = [{"id": "cand-1", "name": "拠点1", "lat": 35.085, "lon": 137.69, "score": 500.0, "elderly": 100}]
        anchors = auto_anchors(candidates, pois, {"candidate_radius_m": 12000, "anchor_snap_radius_m": 1500})
        self.assertEqual(len(anchors), 2)
        self.assertEqual(anchors[0]["name"], "東栄駅")
        self.assertEqual(anchors[1]["name"], "山間スーパー")

    def test_routing_fallback_when_osrm_disabled(self):
        pts = [[35.0, 137.5], [35.05, 137.55]]
        cfg = dict(CONFIG, use_osrm=False, road_detour_factor=1.35)
        matrix = build_road_matrix(pts, cfg)
        self.assertEqual(matrix["source"], "fallback")
        self.assertGreater(matrix["distances_m"][0][1], haversine_m(35.0, 137.5, 35.05, 137.55))

        geom = build_road_geometry(pts, cfg)
        self.assertEqual(geom["source"], "fallback")
        self.assertEqual(geom["coords"], pts)

    def test_routing_osrm_mocked(self):
        table_payload = {
            "code": "Ok",
            "distances": [[0.0, 1200.0], [1200.0, 0.0]],
            "durations": [[0.0, 180.0], [180.0, 0.0]],
        }
        route_payload = {
            "code": "Ok",
            "routes": [
                {
                    "distance": 1250.0,
                    "duration": 185.0,
                    "geometry": {"coordinates": [[137.51, 35.01], [137.52, 35.02], [137.53, 35.03]]},
                }
            ],
        }
        cfg = dict(CONFIG, use_osrm=True, osrm_base_url="https://mock.osrm.local")
        with patch("simulation.routing._fetch_json", return_value=table_payload):
            matrix = build_road_matrix([[35.01, 137.51], [35.03, 137.53]], cfg)
            self.assertEqual(matrix["source"], "osrm")
            self.assertEqual(matrix["distances_m"][0][1], 1200.0)

        with patch("simulation.routing._fetch_json", return_value=route_payload):
            geom = build_road_geometry([[35.01, 137.51], [35.03, 137.53]], cfg)
            self.assertEqual(geom["source"], "osrm")
            self.assertEqual(geom["coords"], [[35.01, 137.51], [35.02, 137.52], [35.03, 137.53]])
            self.assertEqual(geom["distance_m"], 1250.0)

    def test_propose_route_respects_max_minutes_and_anchors(self):
        anchors = [
            {"name": "始点", "lat": 35.00, "lon": 137.50},
            {"name": "終点", "lat": 35.05, "lon": 137.55},
        ]
        candidates = [
            {"id": f"cand-{i}", "name": f"拠点{i}", "lat": 35.01 + i * 0.01, "lon": 137.51 + i * 0.01, "elderly": 50, "score": 100}
            for i in range(6)
        ]
        cfg = dict(CONFIG, max_route_minutes=90, max_stops=10, max_vehicles=2, use_osrm=False)
        proposal = propose_route(candidates, anchors, cfg)
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal["coords"][0], [35.00, 137.50])
        self.assertEqual(proposal["coords"][-1], [35.05, 137.55])
        self.assertGreaterEqual(len(proposal["routes"]), 1)
        for route in proposal["routes"]:
            self.assertLessEqual(route["duration_min"], 90.0)
        if HAS_ORTOOLS:
            self.assertEqual(proposal["solver"], "ortools_vrp")

    def test_propose_route_splits_across_vehicles_for_capacity(self):
        anchors = [
            {"name": "始点", "lat": 35.00, "lon": 137.50},
            {"name": "終点", "lat": 35.00, "lon": 137.50},
        ]
        # 4 hubs each with 200 elderly * 0.04 = 8 pax -> vehicle_capacity=10 forces >= 4 vehicles or 2+ routes
        candidates = [
            {"id": f"cand-{i}", "name": f"拠点{i}", "lat": 35.01 + i * 0.01, "lon": 137.51, "elderly": 200, "score": 500}
            for i in range(4)
        ]
        cfg = dict(CONFIG, vehicle_capacity=10, max_vehicles=3, max_route_minutes=120, trips_per_day=1, use_osrm=False)
        proposal = propose_route(candidates, anchors, cfg)
        self.assertIsNotNone(proposal)
        self.assertGreaterEqual(len(proposal["routes"]), 2)

    def test_generate_advice_fallback(self):
        metrics = {
            "covered_elderly": 150,
            "covered_meshes": 5,
            "mgs_reduction": 1234.5,
            "mgs_reduction_pct": 12.3,
            "estimated_passengers": 6.0,
            "vehicles_required": 1,
            "route_count": 2,
            "route_distance_km": 10.5,
            "route_duration_min": 31.2,
            "routing_source": "osrm",
            "shopping_relieved_meshes": 2,
            "medical_relieved_meshes": 1,
            "top_beneficiaries": [{"mesh_code": "523754521", "improvement": 500.0}],
        }
        advice = generate_advice(metrics, "奥三河", CONFIG)
        self.assertEqual(advice["source"], "fallback")
        self.assertIn("奥三河", advice["summary"])
        self.assertIn("2系統", advice["summary"])
        self.assertTrue(any("OSRM" in caveat for caveat in advice["caveats"]))
        self.assertTrue(any("買い物アクセス改善" in rec for rec in advice["recommendations"]))
        self.assertTrue(any("通院アクセス改善" in rec for rec in advice["recommendations"]))


if __name__ == "__main__":
    unittest.main()

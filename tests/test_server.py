import importlib.util
import unittest

HAS_FASTAPI = importlib.util.find_spec("fastapi") is not None

if HAS_FASTAPI:
    from fastapi import HTTPException
    from server.app import (
        EvaluateRequest,
        PointInput,
        ProposeRequest,
        api_evaluate_route,
        api_propose_route,
        app,
        areas,
        config,
        health,
    )


@unittest.skipUnless(HAS_FASTAPI, "fastapi が未インストールのためスキップ")
class ServerApiTests(unittest.TestCase):
    def test_routes_registered(self):
        paths = {route.path for route in app.routes}
        self.assertIn("/api/health", paths)
        self.assertIn("/api/areas", paths)
        self.assertIn("/api/config", paths)
        self.assertIn("/api/propose-route", paths)
        self.assertIn("/api/evaluate-route", paths)

    def test_health_areas_and_config(self):
        h = health()
        self.assertEqual(h["status"], "ok")
        self.assertGreater(h["mesh_count"], 0)
        area_list = areas()
        area_ids = {item["id"] for item in area_list}
        self.assertTrue({"okumikawa", "chita_south", "atsumi"}.issubset(area_ids))
        cfg = config()
        self.assertIn("vehicle_capacity", cfg)
        self.assertIn("max_vehicles", cfg)

    def test_propose_and_evaluate_route_offline_mode(self):
        payload = api_propose_route(
            ProposeRequest(area="chita_south", anchors=[], constraints={"use_osrm": False})
        )
        self.assertIn("routes", payload["proposal"])
        coords = payload["proposal"]["coords"]
        self.assertGreaterEqual(len(coords), 2)

        evaluated = api_evaluate_route(
            EvaluateRequest(
                area="chita_south",
                route=[PointInput(lat=pt[0], lon=pt[1]) for pt in payload["proposal"]["routes"][0]["waypoints"]],
                constraints={"use_osrm": False},
            )
        )
        self.assertGreaterEqual(evaluated["metrics"]["covered_meshes"], 1)

    def test_unknown_area_raises_404(self):
        with self.assertRaises(HTTPException) as ctx:
            api_propose_route(ProposeRequest(area="unknown-area", anchors=[]))
        self.assertEqual(ctx.exception.status_code, 404)

    def test_empty_route_raises_400(self):
        with self.assertRaises(HTTPException) as ctx:
            api_evaluate_route(EvaluateRequest(area="okumikawa", route=[]))
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()

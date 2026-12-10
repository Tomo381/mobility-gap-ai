import math

from .geometry import haversine_m
from .routing import build_road_geometry, build_road_matrix

try:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2

    HAS_ORTOOLS = True
except ImportError:
    HAS_ORTOOLS = False

ROUTE_COLORS = ["#7c3aed", "#0284c7", "#059669", "#d97706", "#db2777"]


def _is_same_point(a, b):
    return haversine_m(a["lat"], a["lon"], b["lat"], b["lon"]) < 50.0


def _build_node_list(candidates, anchors, config):
    start = anchors[0]
    end = anchors[-1]
    max_stops = int(config.get("max_stops", 20))
    radius = float(config.get("candidate_radius_m", 12000))

    pool = [item for item in candidates if haversine_m(start["lat"], start["lon"], item["lat"], item["lon"]) <= radius]
    if not pool:
        pool = list(candidates)
    stops = list(pool[:max_stops])

    mid_anchors = [
        {
            "id": f"anchor-{idx + 2}",
            "name": anchor.get("name") or f"指定拠点{idx + 2}",
            "lat": float(anchor["lat"]),
            "lon": float(anchor["lon"]),
            "elderly": 0,
            "score": 100000.0,
            "mandatory": True,
        }
        for idx, anchor in enumerate(anchors[1:-1])
    ]

    nodes = [
        {
            "lat": float(start["lat"]),
            "lon": float(start["lon"]),
            "name": start.get("name") or "始点",
            "elderly": 0,
            "score": 0.0,
            "kind": "depot",
        }
    ]
    for anchor in mid_anchors:
        nodes.append(dict(anchor, kind="anchor"))
    for stop in stops:
        nodes.append(dict(stop, kind="stop"))

    same_end = _is_same_point(start, end)
    if not same_end:
        nodes.append(
            {
                "lat": float(end["lat"]),
                "lon": float(end["lon"]),
                "name": end.get("name") or "終点",
                "elderly": 0,
                "score": 0.0,
                "kind": "depot",
            }
        )
        end_idx = len(nodes) - 1
    else:
        end_idx = 0

    return nodes, end_idx, start, end


def _solve_ortools_vrp(nodes, end_idx, matrix, config):
    if not HAS_ORTOOLS:
        return None

    num_nodes = len(nodes)
    num_vehicles = max(1, int(config.get("max_vehicles", 3)))
    max_seconds = int(round(float(config.get("max_route_minutes", 180)) * 60.0))
    dwell_seconds = int(round(float(config.get("dwell_minutes", 3)) * 60.0))
    ride_rate = float(config.get("assumed_daily_ride_rate", 0.04))
    trips_per_day = max(1, int(config.get("trips_per_day", 4)))
    capacity = max(1, int(config.get("vehicle_capacity", 15)))
    demand_scale = 10
    cap_scaled = capacity * demand_scale
    time_limit = max(1, int(config.get("vrp_time_limit_seconds", 2)))

    starts = [0] * num_vehicles
    ends = [end_idx] * num_vehicles
    manager = pywrapcp.RoutingIndexManager(num_nodes, num_vehicles, starts, ends)
    routing = pywrapcp.RoutingModel(manager)

    durations_s = matrix["durations_s"]

    def transit_callback(from_index, to_index):
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        travel = int(round(durations_s[from_node][to_node]))
        service = dwell_seconds if nodes[from_node]["kind"] in ("stop", "anchor") else 0
        return travel + service

    transit_idx = routing.RegisterTransitCallback(transit_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_idx)

    routing.AddDimension(
        transit_idx,
        0,
        max(600, max_seconds),
        True,
        "Time",
    )
    time_dim = routing.GetDimensionOrDie("Time")
    time_dim.SetGlobalSpanCostCoefficient(10)

    def demand_callback(from_index):
        node = nodes[manager.IndexToNode(from_index)]
        if node["kind"] != "stop" or ride_rate <= 0:
            return 0
        raw = int(round(float(node.get("elderly") or 0) * ride_rate / trips_per_day * demand_scale))
        return min(cap_scaled, max(1, raw))

    demand_idx = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_idx,
        0,
        [cap_scaled] * num_vehicles,
        True,
        "Capacity",
    )

    for node_idx, node in enumerate(nodes):
        if node_idx == 0 or (end_idx != 0 and node_idx == end_idx):
            continue
        routing_idx = manager.NodeToIndex(node_idx)
        if node["kind"] == "anchor":
            penalty = 10_000_000
        else:
            penalty = max(3600, int(round(float(node.get("score") or 100.0) * 30.0)))
        routing.AddDisjunction([routing_idx], penalty)

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = time_limit

    solution = routing.SolveWithParameters(params)
    if not solution:
        return None

    vehicle_node_lists = []
    for vehicle_id in range(num_vehicles):
        index = routing.Start(vehicle_id)
        seq = []
        while not routing.IsEnd(index):
            seq.append(manager.IndexToNode(index))
            index = solution.Value(routing.NextVar(index))
        seq.append(manager.IndexToNode(index))
        # Keep non-empty routes (that visit at least one intermediate stop/anchor)
        if len(seq) > 2:
            vehicle_node_lists.append(seq)

    return vehicle_node_lists


def _solve_heuristic_vrp(nodes, end_idx, matrix, config):
    num_vehicles = max(1, int(config.get("max_vehicles", 3)))
    max_seconds = float(config.get("max_route_minutes", 180)) * 60.0
    dwell_seconds = float(config.get("dwell_minutes", 3)) * 60.0
    ride_rate = float(config.get("assumed_daily_ride_rate", 0.04))
    trips_per_day = max(1, int(config.get("trips_per_day", 4)))
    capacity = max(1, int(config.get("vehicle_capacity", 15)))
    durations_s = matrix["durations_s"]

    remaining = [idx for idx, node in enumerate(nodes) if node["kind"] in ("anchor", "stop")]
    routes = []

    for _ in range(num_vehicles):
        if not remaining:
            break
        seq = [0]
        elapsed = 0.0
        load = 0.0
        current = 0
        while remaining:
            best_idx = None
            best_cost = float("inf")
            for cand_idx in remaining:
                stop_load = min(capacity, float(nodes[cand_idx].get("elderly") or 0) * ride_rate / trips_per_day)
                if load + stop_load > capacity + 1e-6:
                    continue
                step_sec = durations_s[current][cand_idx] + dwell_seconds
                return_sec = durations_s[cand_idx][end_idx]
                if elapsed + step_sec + return_sec > max_seconds and len(seq) > 1:
                    continue
                if step_sec < best_cost:
                    best_cost = step_sec
                    best_idx = cand_idx
            if best_idx is None:
                break
            elapsed += durations_s[current][best_idx] + dwell_seconds
            load += min(capacity, float(nodes[best_idx].get("elderly") or 0) * ride_rate / trips_per_day)
            seq.append(best_idx)
            remaining.remove(best_idx)
            current = best_idx

        if len(seq) > 1:
            seq.append(end_idx)
            routes.append(seq)

    return routes


def _format_stop(node):
    return {
        "id": node.get("id"),
        "name": node.get("name"),
        "lat": node["lat"],
        "lon": node["lon"],
        "elderly": node.get("elderly", 0),
        "score": node.get("score", 0),
    }


def propose_route(candidates, anchors, config):
    if not anchors:
        return None

    nodes, end_idx, start, end = _build_node_list(candidates, anchors, config)
    node_coords = [[node["lat"], node["lon"]] for node in nodes]
    matrix = build_road_matrix(node_coords, config)

    use_vrp = bool(config.get("use_vrp", True)) and HAS_ORTOOLS
    vehicle_node_lists = _solve_ortools_vrp(nodes, end_idx, matrix, config) if use_vrp else None
    solver = "ortools_vrp" if vehicle_node_lists is not None else "heuristic_fallback"
    if vehicle_node_lists is None:
        vehicle_node_lists = _solve_heuristic_vrp(nodes, end_idx, matrix, config)

    if not vehicle_node_lists:
        vehicle_node_lists = [[0, end_idx]] if end_idx != 0 else [[0]]

    dwell_min = float(config.get("dwell_minutes", 3))
    ride_rate = float(config.get("assumed_daily_ride_rate", 0.04))
    capacity = max(1, int(config.get("vehicle_capacity", 15)))

    routes = []
    all_stops = []
    visited_stop_indices = set()
    total_distance_m = 0.0
    total_duration_min = 0.0
    total_passengers = 0.0
    routing_sources = set()

    for idx, seq in enumerate(vehicle_node_lists):
        waypoints = [[nodes[n]["lat"], nodes[n]["lon"]] for n in seq]
        geom = build_road_geometry(waypoints, config)
        routing_sources.add(geom["source"])

        mid_indices = [n for n in seq[1:-1] if nodes[n]["kind"] in ("stop", "anchor")]
        if len(seq) == 1:
            mid_indices = []
        v_stops = [_format_stop(nodes[n]) for n in mid_indices]
        for n in mid_indices:
            visited_stop_indices.add(n)
        all_stops.extend(v_stops)

        v_dist_km = round(geom["distance_m"] / 1000.0, 2)
        v_dur_min = round(geom["duration_s"] / 60.0 + dwell_min * len(v_stops), 1)
        v_pax = round(sum(float(stop.get("elderly") or 0) * ride_rate for stop in v_stops), 1)

        total_distance_m += geom["distance_m"]
        total_duration_min += v_dur_min
        total_passengers += v_pax

        routes.append(
            {
                "vehicle_id": idx + 1,
                "color": ROUTE_COLORS[idx % len(ROUTE_COLORS)],
                "waypoints": waypoints,
                "coords": geom["coords"],
                "stops": v_stops,
                "distance_km": v_dist_km,
                "duration_min": v_dur_min,
                "estimated_passengers": v_pax,
                "routing_source": geom["source"],
            }
        )

    total_candidate_stops = sum(1 for n in nodes if n["kind"] == "stop")
    visited_candidate_stops = sum(1 for n in visited_stop_indices if nodes[n]["kind"] == "stop")
    dropped_stops = max(0, total_candidate_stops - visited_candidate_stops)

    routing_source = "osrm" if "osrm" in routing_sources else "fallback"
    vehicles_needed = max(len(routes), math.ceil(total_passengers / capacity)) if total_passengers > 0 else len(routes)

    return {
        "coords": routes[0]["coords"],
        "stops": all_stops,
        "anchors": anchors,
        "routes": routes,
        "solver": solver,
        "routing_source": routing_source,
        "dropped_stops": dropped_stops,
        "distance_km": round(total_distance_m / 1000.0, 2),
        "duration_min": round(total_duration_min, 1),
        "estimated_passengers": round(total_passengers, 1),
        "vehicles": vehicles_needed,
    }

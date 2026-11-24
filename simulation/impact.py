import math

from .geometry import mesh_center, min_distance_to_route, route_distance_m


def _number(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def evaluate_route(features, coords, config):
    buffer_m = float(config.get("route_buffer_m", 400))
    demand_penalty = float(config.get("demand_frequency_penalty", 1.1))
    ride_rate = float(config.get("assumed_daily_ride_rate", 0.04))
    capacity = int(config.get("vehicle_capacity", 15))
    speed = float(config.get("speed_kmh", 25.0))
    dwell = float(config.get("dwell_minutes", 3))

    before_total = 0.0
    after_total = 0.0
    covered_elderly = 0
    covered_meshes = 0
    improved_meshes = 0
    shopping_relieved = 0
    medical_relieved = 0
    covered_codes = []
    beneficiaries = []

    for feature in features:
        props = feature.get("properties", {})
        elderly = _number(props.get("elderly"))
        d_bus = _number(props.get("d_bus"), 9999)
        d_station = _number(props.get("d_station"), 9999)
        bus_penalty = _number(props.get("bus_penalty"), (d_bus / 400.0) * _number(props.get("bus_freq_penalty"), 2.0))
        station_penalty = _number(props.get("station_penalty"), (d_station / 800.0) * _number(props.get("station_freq_penalty"), 2.0))
        old_gap = _number(props.get("gap_score"), elderly * bus_penalty * station_penalty)

        d_route = min_distance_to_route(mesh_center(feature), coords)
        covered = d_route <= buffer_m
        new_bus_penalty = min(bus_penalty, (d_route / 400.0) * demand_penalty) if covered else bus_penalty
        new_gap = elderly * new_bus_penalty * station_penalty
        improvement = max(0.0, old_gap - new_gap)

        before_total += old_gap
        after_total += new_gap
        if covered:
            covered_meshes += 1
            covered_elderly += int(elderly)
            covered_codes.append(str(props.get("mesh_code") or ""))
        if improvement > 0:
            improved_meshes += 1
        if covered and props.get("is_shopping_desert") and _number(props.get("d_supermarket"), 9999) <= 1000:
            shopping_relieved += 1
        if covered and props.get("is_medical_desert") and _number(props.get("d_med"), 9999) <= 1500:
            medical_relieved += 1
        if improvement > 0:
            beneficiaries.append({
                "mesh_code": str(props.get("mesh_code") or ""),
                "elderly": int(elderly),
                "old_gap": round(old_gap, 1),
                "new_gap": round(new_gap, 1),
                "improvement": round(improvement, 1),
                "distance_to_route_m": int(round(d_route))
            })

    beneficiaries.sort(key=lambda item: item["improvement"], reverse=True)
    distance_m = route_distance_m(coords)
    duration_min = distance_m / 1000.0 / speed * 60.0 if speed > 0 else 0.0
    duration_min += dwell * max(0, len(coords) - 2)
    estimated_passengers = covered_elderly * ride_rate
    vehicles = math.ceil(estimated_passengers / capacity) if estimated_passengers > 0 else 0
    reduction = max(0.0, before_total - after_total)

    return {
        "before_total_mgs": round(before_total, 1),
        "after_total_mgs": round(after_total, 1),
        "mgs_reduction": round(reduction, 1),
        "mgs_reduction_pct": round(reduction / before_total * 100.0, 2) if before_total > 0 else 0.0,
        "covered_meshes": covered_meshes,
        "covered_elderly": covered_elderly,
        "improved_meshes": improved_meshes,
        "shopping_relieved_meshes": shopping_relieved,
        "medical_relieved_meshes": medical_relieved,
        "covered_mesh_codes": covered_codes,
        "route_distance_km": round(distance_m / 1000.0, 2),
        "route_duration_min": round(duration_min, 1),
        "estimated_passengers": round(estimated_passengers, 1),
        "vehicles_required": vehicles,
        "top_beneficiaries": beneficiaries[:8]
    }

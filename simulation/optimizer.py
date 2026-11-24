import math

from .geometry import haversine_m, route_distance_m


def _coords(start, stops, end):
    coords = [[start["lat"], start["lon"]]]
    for stop in stops:
        coords.append([stop["lat"], stop["lon"]])
    if end and (end["lat"], end["lon"]) != (start["lat"], start["lon"]):
        coords.append([end["lat"], end["lon"]])
    return coords


def _route_minutes(coords, config, stop_count):
    distance_m = route_distance_m(coords)
    speed = float(config.get("speed_kmh", 25.0))
    travel_minutes = distance_m / 1000.0 / speed * 60.0 if speed > 0 else 0.0
    dwell = float(config.get("dwell_minutes", 3))
    return travel_minutes + dwell * stop_count


def _two_opt(start, stops, end, config):
    best = list(stops)
    if len(best) < 3:
        return best
    changed = True
    while changed:
        changed = False
        best_distance = route_distance_m(_coords(start, best, end))
        for i in range(len(best) - 1):
            for j in range(i + 1, len(best)):
                trial = best[:i] + best[i:j + 1][::-1] + best[j + 1:]
                trial_distance = route_distance_m(_coords(start, trial, end))
                if trial_distance + 1e-6 < best_distance:
                    best = trial
                    best_distance = trial_distance
                    changed = True
    return best


def propose_route(candidates, anchors, config):
    if not anchors:
        return None
    start = anchors[0]
    end = anchors[-1]
    max_stops = int(config.get("max_stops", 20))
    max_minutes = float(config.get("max_route_minutes", 90))
    ride_rate = float(config.get("assumed_daily_ride_rate", 0.04))
    capacity = int(config.get("vehicle_capacity", 15))

    radius = float(config.get("candidate_radius_m", 12000))
    pool = [item for item in candidates if haversine_m(start["lat"], start["lon"], item["lat"], item["lon"]) <= radius]
    if not pool:
        pool = list(candidates)
    stops = list(pool[:max_stops])
    ordered = []
    remaining = list(stops)
    current = start
    while remaining and len(ordered) < max_stops:
        nearest = min(remaining, key=lambda item: haversine_m(current["lat"], current["lon"], item["lat"], item["lon"]))
        ordered.append(nearest)
        remaining.remove(nearest)
        current = nearest

    ordered = _two_opt(start, ordered, end, config)
    while ordered and _route_minutes(_coords(start, ordered, end), config, len(ordered)) > max_minutes:
        ordered.pop()

    coords = _coords(start, ordered, end)
    estimated_passengers = sum(float(stop.get("elderly") or 0) * ride_rate for stop in ordered)
    vehicles = max(1, math.ceil(estimated_passengers / capacity)) if estimated_passengers > 0 else 0

    return {
        "coords": coords,
        "stops": [
            {
                "id": stop.get("id"),
                "name": stop.get("name"),
                "lat": stop["lat"],
                "lon": stop["lon"],
                "elderly": stop.get("elderly", 0),
                "score": stop.get("score", 0)
            }
            for stop in ordered
        ],
        "anchors": anchors,
        "distance_km": round(route_distance_m(coords) / 1000.0, 2),
        "duration_min": round(_route_minutes(coords, config, len(ordered)), 1),
        "estimated_passengers": round(estimated_passengers, 1),
        "vehicles": vehicles
    }

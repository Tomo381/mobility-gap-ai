import json
import os
import urllib.request

from .geometry import haversine_m, route_distance_m

_MATRIX_CACHE = {}
_ROUTE_CACHE = {}
_MAX_CACHE_ITEMS = 128


def _cache_put(cache, key, value):
    if len(cache) >= _MAX_CACHE_ITEMS:
        cache.pop(next(iter(cache)))
    cache[key] = value


def _osrm_base_url(config):
    return (os.environ.get("OSRM_BASE_URL") or config.get("osrm_base_url") or "").strip().rstrip("/")


def _to_lat_lon(point):
    if isinstance(point, dict):
        return float(point["lat"]), float(point["lon"])
    return float(point[0]), float(point[1])


def _fallback_matrix(coords, config):
    speed_kmh = float(config.get("speed_kmh", 25.0))
    speed_mps = max(1.0, speed_kmh * 1000.0 / 3600.0)
    detour = max(1.0, float(config.get("road_detour_factor", 1.35)))
    n = len(coords)
    distances = [[0.0] * n for _ in range(n)]
    durations = [[0.0] * n for _ in range(n)]
    for i in range(n):
        lat1, lon1 = coords[i]
        for j in range(n):
            if i == j:
                continue
            d = haversine_m(lat1, lon1, coords[j][0], coords[j][1]) * detour
            distances[i][j] = d
            durations[i][j] = d / speed_mps
    return {"source": "fallback", "distances_m": distances, "durations_s": durations}


def _fetch_json(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "mobility-gap-ai/1.6"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def build_road_matrix(points, config):
    """Build pairwise road distance (m) and duration (s) matrices via OSRM, with geometric fallback."""
    coords = [_to_lat_lon(p) for p in points]
    if len(coords) < 2:
        n = len(coords)
        return {"source": "fallback", "distances_m": [[0.0] * n for _ in range(n)], "durations_s": [[0.0] * n for _ in range(n)]}

    use_osrm = bool(config.get("use_osrm", True))
    base_url = _osrm_base_url(config)
    if not use_osrm or not base_url:
        return _fallback_matrix(coords, config)

    key = (base_url, tuple((round(lat, 5), round(lon, 5)) for lat, lon in coords))
    if key in _MATRIX_CACHE:
        return _MATRIX_CACHE[key]

    coord_param = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in coords)
    url = f"{base_url}/table/v1/driving/{coord_param}?annotations=duration,distance"
    timeout = float(config.get("osrm_timeout_seconds", 10))
    try:
        data = _fetch_json(url, timeout)
        if data.get("code") != "Ok":
            return _fallback_matrix(coords, config)
        raw_dist = data.get("distances")
        raw_dur = data.get("durations")
        if not raw_dist or not raw_dur:
            return _fallback_matrix(coords, config)

        fallback = _fallback_matrix(coords, config)
        n = len(coords)
        distances = []
        durations = []
        for i in range(n):
            d_row = []
            t_row = []
            for j in range(n):
                d_val = raw_dist[i][j]
                t_val = raw_dur[i][j]
                d_row.append(float(d_val) if d_val is not None else fallback["distances_m"][i][j])
                t_row.append(float(t_val) if t_val is not None else fallback["durations_s"][i][j])
            distances.append(d_row)
            durations.append(t_row)

        result = {"source": "osrm", "distances_m": distances, "durations_s": durations}
        _cache_put(_MATRIX_CACHE, key, result)
        return result
    except Exception:
        return _fallback_matrix(coords, config)


def _fallback_geometry(coords, config):
    speed_kmh = float(config.get("speed_kmh", 25.0))
    speed_mps = max(1.0, speed_kmh * 1000.0 / 3600.0)
    detour = max(1.0, float(config.get("road_detour_factor", 1.35)))
    dist_m = route_distance_m(coords) * detour
    return {
        "source": "fallback",
        "coords": [[lat, lon] for lat, lon in coords],
        "distance_m": dist_m,
        "duration_s": dist_m / speed_mps,
    }


def build_road_geometry(waypoints, config):
    """Fetch road-snapped polyline and road travel metrics for an ordered sequence of waypoints."""
    coords = [_to_lat_lon(p) for p in waypoints]
    if len(coords) < 2:
        return {"source": "fallback", "coords": [[lat, lon] for lat, lon in coords], "distance_m": 0.0, "duration_s": 0.0}

    # Collapse consecutive identical points before calling OSRM
    deduped = [coords[0]]
    for pt in coords[1:]:
        if haversine_m(deduped[-1][0], deduped[-1][1], pt[0], pt[1]) >= 1.0:
            deduped.append(pt)
    if len(deduped) < 2:
        return {"source": "fallback", "coords": [[lat, lon] for lat, lon in coords], "distance_m": 0.0, "duration_s": 0.0}

    use_osrm = bool(config.get("use_osrm", True))
    base_url = _osrm_base_url(config)
    if not use_osrm or not base_url:
        return _fallback_geometry(coords, config)

    key = (base_url, tuple((round(lat, 5), round(lon, 5)) for lat, lon in deduped))
    if key in _ROUTE_CACHE:
        return _ROUTE_CACHE[key]

    coord_param = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in deduped)
    url = f"{base_url}/route/v1/driving/{coord_param}?overview=full&geometries=geojson"
    timeout = float(config.get("osrm_timeout_seconds", 10))
    try:
        data = _fetch_json(url, timeout)
        if data.get("code") != "Ok" or not data.get("routes"):
            return _fallback_geometry(coords, config)
        route = data["routes"][0]
        geom = route.get("geometry", {}).get("coordinates", [])
        if not geom:
            return _fallback_geometry(coords, config)
        snapped_coords = [[round(pt[1], 6), round(pt[0], 6)] for pt in geom]
        result = {
            "source": "osrm",
            "coords": snapped_coords,
            "distance_m": float(route.get("distance", 0.0)),
            "duration_s": float(route.get("duration", 0.0)),
        }
        _cache_put(_ROUTE_CACHE, key, result)
        return result
    except Exception:
        return _fallback_geometry(coords, config)

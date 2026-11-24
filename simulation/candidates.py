import csv
import json
import os

from .geometry import haversine_m, mesh_center


def load_mesh_features(data_dir):
    path = os.path.join(data_dir, "aichi_mobility_gap_mesh.geojson")
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)["features"]


def filter_features_by_bbox(features, bbox):
    min_lat, min_lon, max_lat, max_lon = bbox
    result = []
    for feature in features:
        lat, lon = mesh_center(feature)
        if min_lat <= lat <= max_lat and min_lon <= lon <= max_lon:
            result.append(feature)
    return result


def demand_score(props):
    elderly = float(props.get("elderly") or 0)
    gap = float(props.get("gap_score") or 0)
    multiplier = 1.3 if props.get("is_shopping_desert") or props.get("is_medical_desert") else 1.0
    return elderly * (gap / 1000.0 + 0.5) * multiplier


def build_candidates(features, config):
    min_level = int(config.get("candidate_min_gap_level", 3))
    cell = float(config.get("candidate_grid_deg", 0.01))
    max_candidates = int(config.get("max_candidates", 24))
    groups = {}

    for feature in features:
        props = feature.get("properties", {})
        if int(props.get("gap_level") or 1) < min_level:
            continue
        score = demand_score(props)
        if score <= 0:
            continue
        lat, lon = mesh_center(feature)
        key = (int(lat / cell), int(lon / cell))
        group = groups.setdefault(key, {
            "score_sum": 0.0,
            "elderly_sum": 0.0,
            "lat_sum": 0.0,
            "lon_sum": 0.0,
            "meshes": []
        })
        group["score_sum"] += score
        group["elderly_sum"] += float(props.get("elderly") or 0)
        group["lat_sum"] += lat * score
        group["lon_sum"] += lon * score
        group["meshes"].append(str(props.get("mesh_code") or ""))

    ranked = sorted(groups.values(), key=lambda item: item["score_sum"], reverse=True)[:max_candidates]
    candidates = []
    for index, group in enumerate(ranked, start=1):
        total_score = group["score_sum"]
        candidates.append({
            "id": f"cand-{index}",
            "name": f"需要拠点 {index} ({group['meshes'][0]})",
            "lat": round(group["lat_sum"] / total_score, 6),
            "lon": round(group["lon_sum"] / total_score, 6),
            "score": round(total_score, 1),
            "elderly": int(group["elderly_sum"]),
            "mesh_count": len(group["meshes"])
        })
    return candidates


def load_pois(data_dir, bbox):
    min_lat, min_lon, max_lat, max_lon = bbox
    pois = []

    station_path = os.path.join(data_dir, "aichi_stations.geojson")
    with open(station_path, "r", encoding="utf-8") as handle:
        station_data = json.load(handle)
    for feature in station_data.get("features", []):
        lon, lat = feature["geometry"]["coordinates"]
        if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
            continue
        props = feature.get("properties", {})
        pois.append({
            "name": props.get("name", "駅"),
            "kind": "駅",
            "lat": lat,
            "lon": lon
        })

    csv_sources = [
        ("aichi_bus_stops.csv", "stop_name", "stop_lat", "stop_lon", lambda row: row.get("operator") or "バス停"),
        ("aichi_medical_facilities.csv", "name", "lat", "lon", lambda row: row.get("category") or "医療機関"),
        ("aichi_commercial_facilities.csv", "name", "lat", "lon", lambda row: row.get("category") or "商業施設")
    ]
    for filename, name_key, lat_key, lon_key, kind_fn in csv_sources:
        path = os.path.join(data_dir, filename)
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                try:
                    lat = float(row.get(lat_key) or 0)
                    lon = float(row.get(lon_key) or 0)
                except ValueError:
                    continue
                if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
                    continue
                pois.append({
                    "name": row.get(name_key) or "地点",
                    "kind": kind_fn(row),
                    "lat": lat,
                    "lon": lon
                })
    return pois


def snap_anchor(point, pois, config):
    lat = float(point.get("lat"))
    lon = float(point.get("lon"))
    radius = float(config.get("anchor_snap_radius_m", 1500))
    best = None
    best_distance = float("inf")
    for poi in pois:
        distance = haversine_m(lat, lon, poi["lat"], poi["lon"])
        if distance < best_distance:
            best = poi
            best_distance = distance
    if best is not None and best_distance <= radius:
        return {
            "name": best["name"],
            "kind": best["kind"],
            "lat": best["lat"],
            "lon": best["lon"],
            "snapped": True,
            "distance_m": int(round(best_distance))
        }
    return {
        "name": point.get("name") or "指定地点",
        "kind": point.get("kind") or "地点",
        "lat": lat,
        "lon": lon,
        "snapped": False,
        "distance_m": int(round(best_distance)) if best else None
    }


def _nearest_poi(point, pois, kinds=None, max_distance_m=None):
    pool = [poi for poi in pois if kinds is None or poi["kind"] in kinds]
    if max_distance_m is not None:
        pool = [poi for poi in pool if haversine_m(point["lat"], point["lon"], poi["lat"], poi["lon"]) <= max_distance_m]
    if not pool:
        return None
    return min(pool, key=lambda poi: haversine_m(point["lat"], point["lon"], poi["lat"], poi["lon"]))


def auto_anchors(candidates, pois, config):
    if not candidates:
        return []
    target = candidates[0]
    radius = float(config.get("candidate_radius_m", 12000))
    station = _nearest_poi(target, pois, {"駅"}, radius)
    destination = _nearest_poi(target, pois, {"スーパーマーケット", "ドラッグストア", "病院", "診療所・クリニック", "医療機関"}, radius)
    start = snap_anchor({
        "lat": station["lat"] if station else target["lat"],
        "lon": station["lon"] if station else target["lon"],
        "name": station["name"] if station else "需要拠点"
    }, pois, config)
    end_source = destination or station
    end = snap_anchor({
        "lat": end_source["lat"] if end_source else target["lat"],
        "lon": end_source["lon"] if end_source else target["lon"],
        "name": end_source["name"] if end_source else "需要拠点"
    }, pois, config)
    if (start["lat"], start["lon"]) == (end["lat"], end["lon"]):
        end = dict(start)
    return [start, end]

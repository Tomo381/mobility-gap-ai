import math

EARTH_RADIUS_M = 6371000.0


def haversine_m(lat1, lon1, lat2, lon2):
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def mesh_center(feature):
    ring = feature["geometry"]["coordinates"][0]
    lons = [point[0] for point in ring]
    lats = [point[1] for point in ring]
    return (min(lats) + max(lats)) / 2.0, (min(lons) + max(lons)) / 2.0


def point_segment_distance_m(point, start, end):
    plat, plon = point
    alat, alon = start
    blat, blon = end
    if haversine_m(alat, alon, blat, blon) < 1e-6:
        return haversine_m(plat, plon, alat, alon)
    lat0 = (alat + blat) / 2.0
    m_per_lat = 110540.0
    m_per_lon = 111320.0 * math.cos(math.radians(lat0))
    ax = 0.0
    ay = 0.0
    bx = (blon - alon) * m_per_lon
    by = (blat - alat) * m_per_lat
    px = (plon - alon) * m_per_lon
    py = (plat - alat) * m_per_lat
    dx = bx - ax
    dy = by - ay
    length_sq = dx * dx + dy * dy
    t = max(0.0, min(1.0, (px * dx + py * dy) / length_sq))
    cx = ax + t * dx
    cy = ay + t * dy
    return math.hypot(px - cx, py - cy)


def route_distance_m(coords):
    if len(coords) < 2:
        return 0.0
    return sum(haversine_m(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1]) for i in range(len(coords) - 1))


def min_distance_to_route(point, coords):
    if not coords:
        return float("inf")
    if len(coords) == 1:
        return haversine_m(point[0], point[1], coords[0][0], coords[0][1])
    return min(point_segment_distance_m(point, coords[i], coords[i + 1]) for i in range(len(coords) - 1))

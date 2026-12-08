"""Itinerary generator: groups places into days respecting visit time, daily limit and travel time."""
import math
import pandas as pd
from . import config as C


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two lat/lon coordinates."""
    la1, lo1, la2, lo2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(min(1.0, h)))


def km_between(a, b) -> float:
    return haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]) * C.ROAD_FACTOR


def travel_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """Estimated one-way travel distance between two cities (road-scaled for <=1500 km)."""
    straight = haversine_km(lat1, lon1, lat2, lon2)
    if straight < 5:
        return 10
    return max(10, round(straight * 1.2)) if straight <= 1500 else round(straight)


def build_city_coords(df: pd.DataFrame, extra_cached: dict | None = None) -> dict[str, tuple[float, float]]:
    """Build a mapping of city/destination name -> (lat, lon) from EXTRA_CITIES, df centroids, and cache."""
    coords = dict(C.EXTRA_CITIES)
    if extra_cached:
        for k, v in extra_cached.items():
            if v and len(v) == 2:
                coords[k] = (float(v[0]), float(v[1]))
    if df is not None and not df.empty and {"destination", "lat", "lon"} <= set(df.columns):
        centroids = df.groupby("destination")[["lat", "lon"]].mean()
        for dest, row in centroids.iterrows():
            coords[str(dest)] = (float(row["lat"]), float(row["lon"]))
    return coords


def resolve_city_coords(
    place: str,
    df: pd.DataFrame | None = None,
    extra_cached: dict | None = None,
) -> tuple[str, tuple[float, float]] | None:
    """Resolve a typed city name to ``(canonical_name, (lat, lon))`` or ``None``."""
    q = (place or "").strip()
    if not q:
        return None
    coords = build_city_coords(df, extra_cached)
    ql = q.casefold()
    by_lower = {k.casefold(): k for k in coords}
    if ql in by_lower:
        k = by_lower[ql]
        return k, coords[k]
    alias = C.CITY_ALIASES.get(ql)
    if alias and alias.casefold() in by_lower:
        k = by_lower[alias.casefold()]
        return k, coords[k]
    if len(ql) >= 3:
        for lk, k in by_lower.items():
            if lk.startswith(ql):
                return k, coords[k]
        for lk, k in by_lower.items():
            if ql in lk:
                return k, coords[k]
    return None


def fmt(h: float) -> str:
    m = int(round(h * 60))
    return f"{m // 60:02d}:{m % 60:02d}"


def build_itinerary(places: pd.DataFrame, days: int):
    """Greedy: each day starts with the best-ranked unscheduled place, then keeps adding the
    nearest place that still fits before DAY_END. Lunch is inserted around midday."""
    remaining = places.sort_values("score", ascending=False).to_dict("records")
    plan = []
    seq = 0
    for d in range(1, days + 1):
        t, pos, stops, lunch_done, n_sights = C.DAY_START, None, [], False, 0
        while remaining and n_sights < C.MAX_STOPS_PER_DAY:
            if not lunch_done and t >= C.LUNCH_AT:
                stops.append({"start": fmt(t), "end": fmt(t + C.LUNCH_HOURS), "what": "Lunch break", "kind": "meal"})
                t += C.LUNCH_HOURS
                lunch_done = True
            options = []
            for p in remaining:
                dist_km = 0.0 if pos is None else km_between(pos, p)
                travel = dist_km / C.TRAVEL_SPEED_KMH
                if t + travel + p["visit_hours"] <= C.DAY_END:
                    options.append((travel, dist_km, p))
            if not options:
                break
            if pos is None:
                travel, dist_km, p = options[0]            # best-ranked place starts the day
            else:
                travel, dist_km, p = min(options, key=lambda x: x[0])   # then nearest that fits
            if pos is not None and travel > 0:
                stops.append({
                    "start": fmt(t),
                    "end": fmt(t + travel),
                    "what": f"Travel to {p['name']} ({dist_km:.1f} km)",
                    "kind": "travel",
                    "from_name": pos["name"],
                    "to_name": p["name"],
                    "distance_km": round(dist_km, 2),
                    "from_lat": float(pos["lat"]),
                    "from_lon": float(pos["lon"]),
                    "to_lat": float(p["lat"]),
                    "to_lon": float(p["lon"]),
                })
                t += travel
            seq += 1
            stops.append({
                "start": fmt(t),
                "end": fmt(t + p["visit_hours"]),
                "what": p["name"],
                "kind": "visit",
                "seq": seq,
                "cost": p["entry_cost"],
                "activity": p["activity_type"],
                "lat": float(p["lat"]),
                "lon": float(p["lon"]),
                "rating": float(p.get("rating", 4.3)),
                "visit_hours": float(p["visit_hours"]),
                "tags": str(p.get("tags", "")),
            })
            t += p["visit_hours"]
            pos = p
            n_sights += 1
            remaining.remove(p)
        plan.append({"day": d, "stops": stops})
    return plan, [p["name"] for p in remaining]

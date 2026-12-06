"""Module B - wind-driven plume / hotspot predictor.

A screening-level advection-diffusion model (NOT a regulatory dispersion model):

* Every zone whose AQI is above the city background (median AQI) is treated as a
  continuous source whose "excess AQI" is carried downwind.
* The plume front travels at the source zone's wind speed, so a target 12 km downwind at
  3 m/s is first reached after ~1.1 h; before that it receives nothing.
* Lateral spread = Briggs-style growth + wind-direction meander that grows with time.
* Concentration thins with distance (lateral spreading + decay) and with stronger wind.
* Predicted AQI = target's current AQI + sum of arriving plume contributions.
* Risk score = predicted AQI x sensitivity multiplier (schools / hospitals nearby).
"""
import math
import statistics

from aqi import risk_level
from geo import en_offset_m, offset

SIGMA0 = 1000.0          # initial plume half-width (m) ~ size of a ward
DECAY_LENGTH = 40000.0   # m, removal / vertical mixing
MAX_AQI = 500.0


def sigma_y(along_m, hours):
    briggs = 0.16 * along_m * (1.0 + 0.0004 * along_m) ** -0.5
    meander = along_m * math.tan(math.radians(min(10.0 + 2.0 * hours, 45.0)))
    return math.sqrt(briggs ** 2 + meander ** 2) + SIGMA0


def contribution(src, tgt, hours, excess):
    """AQI points that the plume of `src` adds at `tgt` after `hours`."""
    if excess <= 0 or hours <= 0:
        return 0.0
    u = max(src["wind_speed"], 0.3)
    bearing = math.radians((src["wind_deg"] + 180.0) % 360.0)  # wind_deg = direction wind comes FROM
    east, north = en_offset_m(src["lat"], src["lng"], tgt["lat"], tgt["lng"])
    along = east * math.sin(bearing) + north * math.cos(bearing)
    cross = east * math.cos(bearing) - north * math.sin(bearing)
    if along <= 0:
        return 0.0
    t_arrive = along / (u * 3600.0)
    if hours <= t_arrive:
        return 0.0
    ramp = min(1.0, (hours - t_arrive) / max(0.5, 0.3 * t_arrive))
    sy = sigma_y(along, hours)
    lateral = math.exp(-0.5 * (cross / sy) ** 2)
    spread = SIGMA0 / sy
    decay = math.exp(-along / DECAY_LENGTH)
    wind = min(1.5, max(0.4, 2.5 / max(u, 0.5)))
    return excess * ramp * lateral * spread * decay * wind


def sensitivity(zone):
    return min(1.6, 1.0 + 0.05 * zone.get("schools", 0) + 0.10 * zone.get("hospitals", 0))


def background(states):
    return statistics.median([s["aqi"] for s in states]) if states else 0.0


def forecast(states, horizons):
    """states: list of dicts (zone + latest reading merged).
    Returns {horizon: {zone_id: {...}}} including horizon 0 (= now)."""
    bg = background(states)
    sources = [(s, max(0.0, s["aqi"] - bg)) for s in states]
    out = {}
    for h in [0] + list(horizons):
        per_zone = {}
        for tgt in states:
            added, parts = 0.0, []
            if h > 0:
                for src, excess in sources:
                    if src["zone_id"] == tgt["zone_id"]:
                        continue
                    c = contribution(src, tgt, h, excess)
                    if c >= 0.5:
                        parts.append((src["zone_id"], c))
                        added += c
            predicted = min(MAX_AQI, tgt["aqi"] + added)
            score = predicted * sensitivity(tgt)
            parts.sort(key=lambda p: -p[1])
            per_zone[tgt["zone_id"]] = {
                "zone_id": tgt["zone_id"],
                "horizon": h,
                "current_aqi": round(tgt["aqi"]),
                "added_aqi": round(added, 1),
                "predicted_aqi": round(predicted),
                "risk_score": round(score, 1),
                "risk_level": risk_level(score),
                "top_source": parts[0][0] if parts else None,
                "sources": [{"zone_id": z, "added": round(v, 1)} for z, v in parts[:3]],
            }
        out[h] = per_zone
    return out


def plume_polygon(src, hours, length_cap=30000.0, steps=14):
    """Teardrop polygon [[lat, lng], ...] describing the plume footprint for map display."""
    u = max(src["wind_speed"], 0.3)
    length = min(u * 3600.0 * hours, length_cap)
    bearing = (src["wind_deg"] + 180.0) % 360.0
    left, right = [], []
    for k in range(steps + 1):
        x = length * k / steps
        cx = offset(src["lat"], src["lng"], bearing, x)
        w = 1.5 * sigma_y(x, hours) if x > 0 else 1.5 * SIGMA0
        left.append(list(offset(cx[0], cx[1], bearing - 90.0, w)))
        right.append(list(offset(cx[0], cx[1], bearing + 90.0, w)))
    return left + right[::-1]


def plumes(states, hours, min_excess=25.0):
    bg = background(states)
    result = []
    if hours <= 0:
        return result
    for s in states:
        excess = s["aqi"] - bg
        if excess >= min_excess:
            result.append({
                "source_zone_id": s["zone_id"],
                "source_name": s["name"],
                "excess": round(excess),
                "bearing": round((s["wind_deg"] + 180.0) % 360.0),
                "polygon": plume_polygon(s, hours),
            })
    return result

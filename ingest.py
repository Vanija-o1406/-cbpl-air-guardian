"""Module A (part 1) - live data ingestion from Open-Meteo, with a synthetic fallback feed.

Open-Meteo needs no API key.  If the internet (or the API) is unavailable the system falls back to
a deterministic synthetic feed, so the demo never dies in a viva room with bad Wi-Fi.
"""
import datetime as dt
import json
import math
import random
import urllib.parse
import urllib.request

import config
from aqi import aqi_from_pollutants

AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
WX_URL = "https://api.open-meteo.com/v1/forecast"
AIR_VARS = "us_aqi,pm10,pm2_5,nitrogen_dioxide,sulphur_dioxide,carbon_monoxide"
WX_VARS = "wind_speed_10m,wind_direction_10m"


def _utc_now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _get_json(url, params):
    full = url + "?" + urllib.parse.urlencode(params, safe=",")
    req = urllib.request.Request(full, headers={"User-Agent": "AirGuardians/1.0 (student project)"})
    with urllib.request.urlopen(req, timeout=config.HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _as_list(data):
    return data if isinstance(data, list) else [data]


def _coords(zones):
    return {"latitude": ",".join(str(z["lat"]) for z in zones),
            "longitude": ",".join(str(z["lng"]) for z in zones)}


def _num(v, default=0.0):
    return default if v is None else float(v)


# ------------------------------------------------------------------ live
def fetch_live(zones):
    """One reading per zone from the live APIs. Raises on any failure."""
    c = _coords(zones)
    air = _as_list(_get_json(AIR_URL, dict(c, current=AIR_VARS, timezone="GMT")))
    wx = _as_list(_get_json(WX_URL, dict(c, current=WX_VARS, wind_speed_unit="ms", timezone="GMT")))
    if len(air) != len(zones) or len(wx) != len(zones):
        raise RuntimeError("Unexpected API response size")
    now = _iso(_utc_now())
    out = []
    for z, a, w in zip(zones, air, wx):
        ac, wc = a["current"], w["current"]
        pm25, pm10 = ac.get("pm2_5"), ac.get("pm10")
        aqi = ac.get("us_aqi")
        if aqi is None:
            aqi = aqi_from_pollutants(pm25, pm10)
        if aqi is None:
            raise RuntimeError("No AQI for zone %s" % z["zone_id"])
        out.append({
            "zone_id": z["zone_id"], "timestamp": now, "aqi": float(aqi),
            "pm25": _num(pm25), "pm10": _num(pm10),
            "no2": _num(ac.get("nitrogen_dioxide")), "so2": _num(ac.get("sulphur_dioxide")),
            "co": _num(ac.get("carbon_monoxide")),
            "wind_speed": _num(wc.get("wind_speed_10m"), 1.0), "wind_deg": _num(wc.get("wind_direction_10m")),
            "is_simulated": 0, "source": "live"})
    return out


def fetch_live_history(zones):
    """Previous ~24 h of hourly data so the trend charts are filled from the first run."""
    c = _coords(zones)
    air = _as_list(_get_json(AIR_URL, dict(c, hourly=AIR_VARS, past_days=1, forecast_days=1, timezone="GMT")))
    wx = _as_list(_get_json(WX_URL, dict(c, hourly=WX_VARS, wind_speed_unit="ms", past_days=1,
                                         forecast_days=1, timezone="GMT")))
    now = _iso(_utc_now())
    out = []
    for z, a, w in zip(zones, air, wx):
        ah, wh = a["hourly"], w["hourly"]
        n = min(len(ah["time"]), len(wh["time"]))
        for i in range(n):
            ts = ah["time"][i] + ":00Z"
            if ts >= now:
                break
            pm25, pm10 = ah["pm2_5"][i], ah["pm10"][i]
            aqi = ah["us_aqi"][i]
            if aqi is None:
                aqi = aqi_from_pollutants(pm25, pm10)
            if aqi is None:
                continue
            out.append({
                "zone_id": z["zone_id"], "timestamp": ts, "aqi": float(aqi),
                "pm25": _num(pm25), "pm10": _num(pm10),
                "no2": _num(ah["nitrogen_dioxide"][i]), "so2": _num(ah["sulphur_dioxide"][i]),
                "co": _num(ah["carbon_monoxide"][i]),
                "wind_speed": _num(wh["wind_speed_10m"][i], 1.0), "wind_deg": _num(wh["wind_direction_10m"][i]),
                "is_simulated": 0, "source": "live"})
    return out


# ------------------------------------------------------------------ synthetic
def _wind_at(t, zone_id):
    """Smoothly varying, time-deterministic wind shared by all zones (small per-zone jitter)."""
    h = t.timestamp() / 3600.0
    rng = random.Random("%s-%d" % (zone_id, int(h * 4)))
    deg = 285 + 40 * math.sin(2 * math.pi * h / 9.0) + rng.uniform(-8, 8)
    spd = 2.6 + 1.2 * math.sin(2 * math.pi * h / 13.0 + 1.0) + rng.uniform(-0.3, 0.3)
    return max(0.6, min(6.0, spd)), deg % 360


def synth_reading(zone, t=None, source="synthetic"):
    t = t or _utc_now()
    rng = random.Random("%s-%d" % (zone["zone_id"], int(t.timestamp() // 300)))
    local_hour = (t.hour + t.minute / 60.0 + 5.5) % 24
    diurnal = 1.0 + 0.30 * math.cos(2 * math.pi * (local_hour - 7.0) / 24.0)
    pm25 = max(5.0, zone.get("base_pm25", 60) * diurnal * (1 + rng.uniform(-0.12, 0.12)))
    pm10 = pm25 * rng.uniform(1.5, 1.9)
    traffic = 1.4 if zone["zone_type"] == "traffic" else 1.0
    industrial = 2.0 if zone["zone_type"] == "industrial" else 1.0
    no2 = (30 + 0.35 * pm25) * traffic
    so2 = (8 + 0.08 * pm25) * industrial
    co = 500 + 6 * pm25 * traffic
    spd, deg = _wind_at(t, zone["zone_id"])
    return {"zone_id": zone["zone_id"], "timestamp": _iso(t), "aqi": float(aqi_from_pollutants(pm25, pm10)),
            "pm25": round(pm25, 1), "pm10": round(pm10, 1), "no2": round(no2, 1), "so2": round(so2, 1),
            "co": round(co, 0), "wind_speed": round(spd, 2), "wind_deg": round(deg, 0),
            "is_simulated": 1, "source": source}


def synth_history(zones, hours=24):
    now = _utc_now().replace(minute=0, second=0, microsecond=0)
    out = []
    for z in zones:
        for k in range(hours, 0, -1):
            out.append(synth_reading(z, now - dt.timedelta(hours=k - 1) - dt.timedelta(minutes=30)))
    return out


# ------------------------------------------------------------------ entry points
def poll(zones, force_offline=False):
    """Returns {"mode": "live"|"synthetic", "readings": [...], "note": str}."""
    if not force_offline:
        try:
            return {"mode": "live", "readings": fetch_live(zones), "note": "Open-Meteo live data"}
        except Exception as exc:  # network down, API changed, timeout ...
            note = "Live API unavailable (%s) - using synthetic feed" % (str(exc)[:80] or exc.__class__.__name__)
    else:
        note = "Offline mode - using synthetic feed"
    return {"mode": "synthetic", "readings": [synth_reading(z) for z in zones], "note": note}


def history(zones, mode):
    if mode == "synthetic":
        return synth_history(zones)
    try:
        return fetch_live_history(zones)
    except Exception:
        return []

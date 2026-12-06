"""Virtual sensor / incident simulator scenarios (Module A, part 2).

Each scenario ADDS pollutant concentrations (ug/m3; CO in ug/m3) to the real reading of a zone,
scaled by a magnitude slider (0.5 = mild, 1 = typical, 2 = severe).
"""
from aqi import aqi_from_pollutants

SCENARIOS = {
    "chemical_leak": {
        "label": "Industrial chemical leak",
        "description": "Sudden release of SO2/NO2 with fine particulates.",
        "add": {"pm25": 150, "pm10": 100, "no2": 120, "so2": 220, "co": 3000},
    },
    "industrial_smoke": {
        "label": "Industrial smoke stack surge",
        "description": "Heavy smoke from a factory cluster.",
        "add": {"pm25": 180, "pm10": 120, "no2": 40, "so2": 80, "co": 1500},
    },
    "traffic_spike": {
        "label": "Peak rush-hour traffic spike",
        "description": "Gridlock raising NO2, CO and PM2.5.",
        "add": {"pm25": 55, "pm10": 40, "no2": 90, "so2": 5, "co": 2000},
    },
    "construction_dust": {
        "label": "Construction dust storm",
        "description": "Large coarse-dust (PM10) release.",
        "add": {"pm25": 60, "pm10": 260, "no2": 5, "so2": 0, "co": 100},
    },
    "biomass_fire": {
        "label": "Waste / biomass fire",
        "description": "Open burning: very high PM2.5 and CO.",
        "add": {"pm25": 220, "pm10": 150, "no2": 25, "so2": 15, "co": 4000},
    },
}


def apply_scenario(reading, scenario_key, magnitude):
    """Return a NEW reading dict with the scenario overlaid on `reading`."""
    spec = SCENARIOS[scenario_key]
    out = dict(reading)
    for k, v in spec["add"].items():
        out[k] = round((out.get(k) or 0) + v * magnitude, 1)
    out["aqi"] = max(out.get("aqi") or 0, aqi_from_pollutants(out["pm25"], out["pm10"]) or 0)
    out["is_simulated"] = 1
    out["source"] = "incident"
    return out

"""Module C - rule-based mitigation triggers and targeted health advisories."""
from geo import haversine_m

# metric: aqi | pm25 | pm10 | no2 | so2 | co  -> compared with the zone's CURRENT reading
#         forecast_risk_score                 -> compared with the plume forecast (next 6 h)
DEFAULT_RULES = [
    {"rule_id": "R-DUST-01", "name": "Sprinkler misting at construction sites", "kind": "MITIGATION",
     "metric": "aqi", "threshold": 150, "zone_types": "*", "action_type": "SPRINKLER_MISTING",
     "severity": "WARNING", "audience": "Municipal works department",
     "message": "AQI {value:.0f} in {zone}. Order water-sprinkler misting at construction sites and "
                "unpaved roads near {zone}."},
    {"rule_id": "R-DIVERT-01", "name": "Heavy-vehicle diversion", "kind": "MITIGATION",
     "metric": "aqi", "threshold": 200, "zone_types": "traffic,commercial", "action_type": "TRAFFIC_DIVERSION",
     "severity": "CRITICAL", "audience": "Traffic police",
     "message": "AQI {value:.0f} in {zone}. Divert heavy vehicles away from {zone} and enforce "
                "no-idling rules."},
    {"rule_id": "R-NO2-01", "name": "NO2 traffic restriction", "kind": "MITIGATION",
     "metric": "no2", "threshold": 150, "zone_types": "*", "action_type": "TRAFFIC_RESTRICTION",
     "severity": "WARNING", "audience": "Traffic police",
     "message": "NO2 {value:.0f} ug/m3 in {zone}. Restrict diesel vehicles and open signal green-corridors."},
    {"rule_id": "R-SO2-01", "name": "SO2 emission inspection", "kind": "MITIGATION",
     "metric": "so2", "threshold": 100, "zone_types": "*", "action_type": "EMISSION_INSPECTION",
     "severity": "CRITICAL", "audience": "Pollution control board",
     "message": "SO2 {value:.0f} ug/m3 in {zone}. Dispatch inspection team to nearby industrial units."},
    {"rule_id": "R-IND-01", "name": "Industrial shutdown review", "kind": "MITIGATION",
     "metric": "aqi", "threshold": 250, "zone_types": "industrial", "action_type": "INDUSTRY_SHUTDOWN_REVIEW",
     "severity": "CRITICAL", "audience": "Pollution control board",
     "message": "AQI {value:.0f} in industrial zone {zone}. Review temporary shutdown of high-emission units."},
    {"rule_id": "R-HEALTH-01", "name": "Health advisory: vulnerable groups", "kind": "HEALTH_ADVISORY",
     "metric": "aqi", "threshold": 150, "zone_types": "*", "action_type": "HEALTH_ADVISORY",
     "severity": "WARNING", "audience": "Asthma patients, Outdoor workers, Elderly",
     "message": "AQI {value:.0f} in {zone}. Asthma patients, elderly people and outdoor workers within "
                "{radius:.0f} km should limit outdoor exposure and wear N95 masks.{neighbors}"},
    {"rule_id": "R-HEALTH-02", "name": "Health advisory: schools", "kind": "HEALTH_ADVISORY",
     "metric": "aqi", "threshold": 200, "zone_types": "*", "action_type": "SCHOOL_ADVISORY",
     "severity": "CRITICAL", "audience": "School administrators, Children",
     "message": "AQI {value:.0f} in {zone}. School administrators within {radius:.0f} km: cancel outdoor "
                "activities and keep children indoors.{neighbors}"},
    {"rule_id": "R-EARLY-01", "name": "Early warning: plume heading to sensitive zone", "kind": "EARLY_WARNING",
     "metric": "forecast_risk_score", "threshold": 180, "zone_types": "*", "action_type": "EARLY_WARNING",
     "severity": "WARNING", "audience": "Hospitals, School administrators",
     "message": "Pollution plume predicted to raise AQI in {zone} to ~{value:.0f} risk score in about "
                "{eta} h (+{added:.0f} AQI from {source}). Prepare hospitals and schools before it arrives."},
]


def _zone_matches(rule, zone):
    types = (rule.get("zone_types") or "*").strip()
    return types == "*" or zone["zone_type"] in [t.strip() for t in types.split(",")]


def _neighbors_text(zone, zones, radius_km):
    near = [z["name"] for z in zones
            if z["zone_id"] != zone["zone_id"]
            and haversine_m(zone["lat"], zone["lng"], z["lat"], z["lng"]) <= radius_km * 1000.0]
    return (" Also covers: %s." % ", ".join(near)) if near else ""


def evaluate(states, forecast, rules, zones, radius_km, simulated_zone_ids=()):
    """Return a list of candidate alert dicts (not yet de-duplicated).
    states: list of zone+reading dicts; forecast: output of plume.forecast()."""
    names = {z["zone_id"]: z["name"] for z in zones}
    out = []
    for rule in rules:
        if not rule.get("enabled", 1):
            continue
        for s in states:
            if not _zone_matches(rule, s):
                continue
            trigger, extra = None, {}
            if rule["metric"] == "forecast_risk_score":
                if s.get("sensitive_facilities_count", 0) <= 0:
                    continue
                for h in sorted(k for k in forecast if k > 0):
                    f = forecast[h][s["zone_id"]]
                    if f["risk_score"] >= rule["threshold"] and f["added_aqi"] >= 15:
                        trigger = f["risk_score"]
                        extra = {"eta": h, "added": f["added_aqi"],
                                 "source": names.get(f["top_source"], "upwind zones")}
                        break
            else:
                value = s.get(rule["metric"])
                if value is not None and value >= rule["threshold"]:
                    trigger = value
            if trigger is None:
                continue
            fmt = {"value": trigger, "zone": s["name"], "radius": radius_km,
                   "neighbors": _neighbors_text(s, zones, radius_km) if rule["kind"] == "HEALTH_ADVISORY" else ""}
            fmt.update(extra)
            out.append({
                "zone_id": s["zone_id"], "rule_id": rule["rule_id"], "kind": rule["kind"],
                "severity": rule["severity"], "action_type": rule["action_type"],
                "title": "%s - %s" % (rule["name"], s["name"]),
                "message": rule["message"].format(**fmt), "audience": rule.get("audience", ""),
                "trigger_value": round(float(trigger), 1),
                "is_simulated": s["zone_id"] in simulated_zone_ids})
    return out

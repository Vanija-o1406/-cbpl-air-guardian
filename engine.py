"""Orchestrator: polling, incident overlay, forecasting, rule evaluation, API snapshots."""
import threading
import time

import aqi as aqi_mod
import config
import db
import events
import ingest
import plume
import routing
import rules as rules_mod
import scenarios


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.city = ""
        self.zones = []
        self.grid = None
        self.status = {"mode": "starting", "note": "", "last_poll": None}
        self._last_poll = 0.0

    # ------------------------------------------------------------ lifecycle
    def start(self):
        db.init()
        self.city, zone_defs = config.load_zones()
        db.sync_zones(zone_defs)
        db.seed_rules(rules_mod.DEFAULT_RULES)
        self.zones = db.get_zones()
        self.grid = routing.Grid(self.zones)
        self.poll(initial=True)

    def tick(self):
        """Called every few seconds by the background thread."""
        if db.expire_incidents():
            events.log("info", "Simulated incident expired - zone returning to live readings")
            self.recompute()
        if time.time() - self._last_poll >= config.LIVE_POLL_SECONDS:
            self.poll()

    def poll(self, initial=False):
        with self.lock:
            result = ingest.poll(self.zones, force_offline=config.OFFLINE)
            if any(db.count_readings(z["zone_id"]) < 6 for z in self.zones):
                db.insert_readings(ingest.history(self.zones, result["mode"]))  # before "now" rows
            db.insert_readings(result["readings"])
            self._last_poll = time.time()
            self.status = {"mode": result["mode"], "note": result["note"], "last_poll": db.utcnow()}
            events.log("info" if result["mode"] == "live" else "warn",
                       "Telemetry refreshed for %d zones (%s)" % (len(self.zones), result["note"]))
            self.recompute()

    # ------------------------------------------------------------ core cycle
    def recompute(self):
        with self.lock:
            self._apply_incidents()
            states = self.states()
            if not states:
                return
            fc = plume.forecast(states, config.FORECAST_HORIZONS)
            db.replace_forecasts(fc)
            self._run_rules(states, fc)
            events.notify_update()

    def _apply_incidents(self):
        base = db.latest_per_zone(base_only=True)
        latest = db.latest_per_zone()
        by_zone = {}
        for inc in db.active_incidents():
            by_zone.setdefault(inc["zone_id"], []).append(inc)
        new_rows = []
        for zid, b in base.items():
            incs = by_zone.get(zid)
            if incs:
                r = {k: b[k] for k in db.READING_COLS}
                for inc in incs:
                    r = scenarios.apply_scenario(r, inc["scenario"], inc["magnitude"])
                r["timestamp"] = db.utcnow()
                new_rows.append(r)
            elif latest.get(zid, {}).get("source") == "incident":
                r = {k: b[k] for k in db.READING_COLS}
                r["timestamp"] = db.utcnow()
                new_rows.append(r)
        db.insert_readings(new_rows)

    def states(self):
        latest = db.latest_per_zone()
        out = []
        for z in self.zones:
            r = latest.get(z["zone_id"])
            if r:
                s = dict(z)
                s.update({k: r[k] for k in ("aqi", "pm25", "pm10", "no2", "so2", "co", "wind_speed", "wind_deg",
                                            "is_simulated", "source", "timestamp")})
                out.append(s)
        return out

    def _run_rules(self, states, fc):
        sim_zones = {i["zone_id"] for i in db.active_incidents()}
        cands = rules_mod.evaluate(states, fc, db.get_rules(), self.zones,
                                   config.HEALTH_ADVISORY_RADIUS_KM, sim_zones)
        open_keys = db.open_alert_keys()
        for c in cands:
            key = (c["zone_id"], c["rule_id"])
            if key in open_keys:
                continue
            db.create_alert(c)
            open_keys.add(key)
            events.log("alert" if c["severity"] == "CRITICAL" else "warn",
                       "%s ticket: %s" % (c["severity"], c["title"]))

    # ------------------------------------------------------------ API snapshots
    def overview(self):
        states = self.states()
        incidents = db.active_incidents()
        sim = {i["zone_id"] for i in incidents}
        fc = plume.forecast(states, [3])
        items = []
        for s in states:
            label, color = aqi_mod.band(s["aqi"])
            items.append({
                "zone_id": s["zone_id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"],
                "zone_type": s["zone_type"], "schools": s["schools"], "hospitals": s["hospitals"],
                "aqi": round(s["aqi"]), "band": label, "color": color, "pm25": round(s["pm25"], 1),
                "pm10": round(s["pm10"], 1), "no2": round(s["no2"], 1), "so2": round(s["so2"], 1),
                "co": round(s["co"]), "wind_speed": round(s["wind_speed"], 1), "wind_deg": round(s["wind_deg"]),
                "downwind_bearing": round((s["wind_deg"] + 180) % 360), "timestamp": s["timestamp"],
                "simulated": s["zone_id"] in sim or bool(s["is_simulated"]),
                "under_incident": s["zone_id"] in sim,
                "risk_3h": fc[3][s["zone_id"]]["risk_level"]})
        avg = sum(i["aqi"] for i in items) / len(items) if items else 0
        worst = max(items, key=lambda i: i["aqi"]) if items else None
        open_alerts = db.list_alerts("OPEN")
        return {"city": self.city, "status": self.status, "zones": items,
                "kpi": {"city_avg_aqi": round(avg), "city_avg_band": aqi_mod.band(avg)[0],
                        "city_avg_color": aqi_mod.band(avg)[1],
                        "worst_zone": worst["name"] if worst else None,
                        "worst_aqi": worst["aqi"] if worst else None,
                        "worst_color": worst["color"] if worst else None,
                        "active_alerts": len(open_alerts),
                        "critical_alerts": sum(1 for a in open_alerts if a["severity"] == "CRITICAL"),
                        "active_incidents": len(incidents)}}

    def forecast_view(self, horizon):
        states = self.states()
        hs = sorted(set(config.FORECAST_HORIZONS + [horizon]))
        fc = plume.forecast(states, hs)
        if horizon not in fc:
            raise ValueError("horizon must be between 0 and 6")
        names = {z["zone_id"]: z["name"] for z in self.zones}
        zones = []
        for s in states:
            f = dict(fc[horizon][s["zone_id"]])
            f.update({"name": s["name"], "lat": s["lat"], "lng": s["lng"], "schools": s["schools"],
                      "hospitals": s["hospitals"],
                      "top_source_name": names.get(f["top_source"]),
                      "color": aqi_mod.band(f["predicted_aqi"])[1],
                      "band": aqi_mod.band(f["predicted_aqi"])[0]})
            zones.append(f)
        zones.sort(key=lambda z: -z["risk_score"])
        winds = [{"zone_id": s["zone_id"], "lat": s["lat"], "lng": s["lng"],
                  "downwind_bearing": round((s["wind_deg"] + 180) % 360),
                  "wind_speed": round(s["wind_speed"], 1)} for s in states]
        return {"horizon": horizon, "zones": zones, "winds": winds, "plumes": plume.plumes(states, horizon)}

    def trends(self, zone_id, hours=24):
        if zone_id not in {z["zone_id"] for z in self.zones}:
            raise ValueError("Unknown zone")
        h = db.history(zone_id, hours)
        return {"zone_id": zone_id, "points": [
            {"t": r["timestamp"], "aqi": r["aqi"], "pm25": r["pm25"], "pm10": r["pm10"], "no2": r["no2"],
             "simulated": r["is_simulated"]} for r in h]}

    def route(self, start, end, mode="walking", horizon=0):
        states = self.states()
        fc = plume.forecast(states, sorted(set(config.FORECAST_HORIZONS + [horizon])))
        if horizon not in fc:
            raise ValueError("horizon must be between 0 and 6")
        pm25 = {}
        for s in states:
            ratio = fc[horizon][s["zone_id"]]["predicted_aqi"] / max(1.0, s["aqi"])
            pm25[s["zone_id"]] = max(1.0, s["pm25"] * ratio)
        field = self.grid.field(pm25)
        res = self.grid.route((float(start["lat"]), float(start["lng"])),
                              (float(end["lat"]), float(end["lng"])), field, mode)
        res["horizon"] = horizon
        return res

    def inject(self, zone_id, scenario, magnitude, duration_min):
        if zone_id not in {z["zone_id"] for z in self.zones}:
            raise ValueError("Unknown zone")
        if scenario not in scenarios.SCENARIOS:
            raise ValueError("Unknown scenario")
        magnitude = min(3.0, max(0.2, float(magnitude)))
        duration_min = min(720, max(1, int(duration_min)))
        inc_id = db.add_incident(zone_id, scenario, magnitude, duration_min)
        name = next(z["name"] for z in self.zones if z["zone_id"] == zone_id)
        events.log("alert", "SIMULATED INCIDENT: %s at %s (x%.1f, %d min)" %
                   (scenarios.SCENARIOS[scenario]["label"], name, magnitude, duration_min))
        self.recompute()
        return inc_id

    def end_incident(self, incident_id=None):
        n = db.end_incident(incident_id)
        if n:
            events.log("info", "Simulated incident ended - %d cleared" % n)
        self.recompute()
        return n

    def reset_demo(self):
        db.end_incident(None)
        db.resolve_all_alerts()
        events.log("info", "Demo reset: incidents cleared and all tickets resolved")
        self.recompute()

    def demo_suggestion(self):
        """Best (source, victim) pair for a viva demo: a spike upwind of a facility-rich zone."""
        states = self.states()
        best = None
        for src in states:
            fake = dict(src)
            for tgt in states:
                if tgt["zone_id"] == src["zone_id"]:
                    continue
                add = plume.contribution(fake, tgt, 3, 250.0)
                score = add * plume.sensitivity(tgt)
                if best is None or score > best["score"]:
                    best = {"score": score, "source": src["zone_id"], "source_name": src["name"],
                            "target": tgt["zone_id"], "target_name": tgt["name"], "added_aqi_3h": round(add)}
        return best

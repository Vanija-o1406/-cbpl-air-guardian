"""Run with:  python -m unittest discover -s tests -v     (from the project folder)"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["AIRGUARDIANS_OFFLINE"] = "1"
os.environ["AIRGUARDIANS_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

import aqi  # noqa: E402
import plume  # noqa: E402
import rules as rules_mod  # noqa: E402
import routing  # noqa: E402
import config  # noqa: E402


def z(zid, lat, lng, aq, wind_deg=270, wind_speed=3.0, schools=0, hospitals=0, ztype="residential"):
    return {"zone_id": zid, "name": zid, "lat": lat, "lng": lng, "aqi": aq, "pm25": aq * 0.4, "pm10": aq * 0.7,
            "no2": 20, "so2": 5, "co": 500, "wind_deg": wind_deg, "wind_speed": wind_speed,
            "schools": schools, "hospitals": hospitals, "sensitive_facilities_count": schools + hospitals,
            "zone_type": ztype}


class AqiMath(unittest.TestCase):
    def test_pm25_breakpoints(self):
        self.assertEqual(aqi.aqi_from_pollutants(pm25=9.0), 50)
        self.assertEqual(aqi.aqi_from_pollutants(pm25=35.4), 100)
        self.assertEqual(aqi.aqi_from_pollutants(pm25=500), 500)

    def test_takes_worst_pollutant(self):
        self.assertGreater(aqi.aqi_from_pollutants(pm25=10, pm10=400), aqi.aqi_from_pollutants(pm25=10))


class PlumeModel(unittest.TestCase):
    def setUp(self):
        # Wind FROM the west (270) blows plume EAST.  A is the source, B is 12 km east, C is 12 km west.
        self.a = z("A", 28.60, 77.20, 300, wind_deg=270, wind_speed=3.0)
        self.b = z("B", 28.60, 77.20 + 0.1225, 60, schools=5, hospitals=3)   # ~12 km east
        self.c = z("C", 28.60, 77.20 - 0.1225, 60)                           # ~12 km west (upwind)

    def test_downwind_gets_pollution_upwind_does_not(self):
        fc = plume.forecast([self.a, self.b, self.c], [1, 3, 6])
        self.assertGreater(fc[3]["B"]["added_aqi"], 20)
        self.assertEqual(fc[3]["C"]["added_aqi"], 0)

    def test_plume_needs_time_to_arrive(self):
        # 12 km at 3 m/s = 1.1 h, so nothing after 1 hour but something after 3
        fc = plume.forecast([self.a, self.b, self.c], [1, 3])
        self.assertEqual(fc[1]["B"]["added_aqi"], 0)
        self.assertGreater(fc[3]["B"]["added_aqi"], 0)

    def test_wind_direction_flip_moves_plume(self):
        self.a["wind_deg"] = 90  # wind from the east now blows west
        fc = plume.forecast([self.a, self.b, self.c], [3])
        self.assertEqual(fc[3]["B"]["added_aqi"], 0)
        self.assertGreater(fc[3]["C"]["added_aqi"], 20)

    def test_sensitive_zone_scores_higher(self):
        fc = plume.forecast([self.a, self.b, self.c], [3])
        b, c = fc[3]["B"], fc[3]["C"]
        self.assertGreater(b["risk_score"] / b["predicted_aqi"], c["risk_score"] / c["predicted_aqi"])

    def test_polygon_points_downwind(self):
        poly = plume.plume_polygon(self.a, 3)
        east_most = max(p[1] for p in poly)
        self.assertGreater(east_most, 77.25)


class RuleEngine(unittest.TestCase):
    def test_threshold_and_zone_type(self):
        states = [z("T", 28.6, 77.2, 210, ztype="traffic"), z("R", 28.7, 77.3, 210, ztype="residential")]
        fc = plume.forecast(states, [1])
        zones = [{"zone_id": s["zone_id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"]} for s in states]
        rules = [dict(r, enabled=1) for r in rules_mod.DEFAULT_RULES]
        out = rules_mod.evaluate(states, fc, rules, zones, 2.0)
        divert = [a for a in out if a["rule_id"] == "R-DIVERT-01"]
        self.assertEqual([a["zone_id"] for a in divert], ["T"])  # only traffic/commercial zones
        self.assertTrue(any(a["rule_id"] == "R-HEALTH-02" and a["zone_id"] == "R" for a in out))

    def test_disabled_rule_is_silent(self):
        states = [z("T", 28.6, 77.2, 400)]
        fc = plume.forecast(states, [1])
        rules = [dict(r, enabled=0) for r in rules_mod.DEFAULT_RULES]
        self.assertEqual(rules_mod.evaluate(states, fc, rules, [states[0]], 2.0), [])


class Routing(unittest.TestCase):
    def test_clean_route_has_lower_dose_and_detours(self):
        zones = [{"zone_id": "mid", "lat": 28.60, "lng": 77.20}, {"zone_id": "w", "lat": 28.60, "lng": 77.00},
                 {"zone_id": "e", "lat": 28.60, "lng": 77.40}, {"zone_id": "n", "lat": 28.80, "lng": 77.20},
                 {"zone_id": "s", "lat": 28.40, "lng": 77.20}]
        g = routing.Grid(zones, nx=45, ny=45)
        # a huge hotspot in the middle, clean air elsewhere
        conc = g.field({"mid": 400, "w": 20, "e": 20, "n": 20, "s": 20})
        r = g.route((28.60, 77.02), (28.60, 77.38), conc, "walking")
        self.assertLessEqual(r["cleanest"]["dose_ug"], r["shortest"]["dose_ug"])
        self.assertGreaterEqual(r["cleanest"]["distance_km"], r["shortest"]["distance_km"])
        self.assertGreater(r["pm25_reduction_pct"], 5)

    def test_outside_city_rejected(self):
        g = routing.Grid([{"zone_id": "a", "lat": 28.5, "lng": 77.1}, {"zone_id": "b", "lat": 28.7, "lng": 77.3}])
        with self.assertRaises(ValueError):
            g.snap(10.0, 10.0)


def call(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app
        app.ENGINE.start()
        cls.srv, port = app.make_server("127.0.0.1", 8765)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % port

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_01_overview_and_static(self):
        ov = call(self.base, "GET", "/api/overview")
        self.assertEqual(len(ov["zones"]), 10)
        self.assertEqual(ov["status"]["mode"], "synthetic")
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn(b"AirGuardians", r.read())

    def test_02_trends_prefilled(self):
        tr = call(self.base, "GET", "/api/trends?zone_id=rohini&hours=24")
        self.assertGreaterEqual(len(tr["points"]), 20)

    def test_03_simulation_creates_tickets_and_raises_aqi(self):
        before = {z["zone_id"]: z["aqi"] for z in call(self.base, "GET", "/api/overview")["zones"]}
        call(self.base, "POST", "/api/reset-demo")
        call(self.base, "POST", "/api/simulate",
             {"zone_id": "mundka", "scenario": "chemical_leak", "magnitude": 1.5, "duration_min": 30})
        after = {z["zone_id"]: z for z in call(self.base, "GET", "/api/overview")["zones"]}
        self.assertGreater(after["mundka"]["aqi"], before["mundka"] + 100)
        self.assertTrue(after["mundka"]["under_incident"])
        alerts = call(self.base, "GET", "/api/alerts?status=OPEN")
        mundka = [a for a in alerts if a["zone_id"] == "mundka"]
        self.assertTrue(any(a["rule_id"] == "R-SO2-01" for a in mundka))
        so2 = [a for a in mundka if a["rule_id"] == "R-SO2-01"][0]
        self.assertEqual(so2["is_simulated"], 1)  # SO2 that high can only come from the injected leak

    def test_04_no_duplicate_tickets(self):
        n1 = len(call(self.base, "GET", "/api/alerts?status=OPEN"))
        call(self.base, "POST", "/api/refresh")
        time.sleep(1.5)
        n2 = len(call(self.base, "GET", "/api/alerts?status=OPEN"))
        self.assertEqual(n1, n2)

    def test_05_ticket_lifecycle(self):
        a = call(self.base, "GET", "/api/alerts?status=OPEN")[0]
        for st in ("ACKNOWLEDGED", "DISPATCHED", "RESOLVED"):
            self.assertEqual(call(self.base, "POST", "/api/alerts/%d/status" % a["alert_id"], {"status": st})["status"], st)

    def test_06_forecast_slider(self):
        f0 = call(self.base, "GET", "/api/forecast?horizon=0")
        f3 = call(self.base, "GET", "/api/forecast?horizon=3")
        self.assertEqual(len(f3["zones"]), 10)
        self.assertTrue(all(z["added_aqi"] == 0 for z in f0["zones"]))
        self.assertTrue(f3["plumes"])  # the spike zone emits a plume

    def test_07_rules_editable(self):
        call(self.base, "PUT", "/api/rules/R-DUST-01", {"threshold": 999, "enabled": False})
        r = [x for x in call(self.base, "GET", "/api/rules") if x["rule_id"] == "R-DUST-01"][0]
        self.assertEqual((r["threshold"], r["enabled"]), (999.0, 0))
        call(self.base, "PUT", "/api/rules/R-DUST-01", {"threshold": 150, "enabled": True})

    def test_08_route(self):
        ov = call(self.base, "GET", "/api/overview")["zones"]
        a = [z for z in ov if z["zone_id"] == "dwarka"][0]
        b = [z for z in ov if z["zone_id"] == "anand-vihar"][0]
        r = call(self.base, "POST", "/api/route",
                 {"start": {"lat": a["lat"], "lng": a["lng"]}, "end": {"lat": b["lat"], "lng": b["lng"]},
                  "mode": "walking", "horizon": 0})
        self.assertGreater(len(r["shortest"]["coords"]), 5)
        self.assertLessEqual(r["cleanest"]["dose_ug"], r["shortest"]["dose_ug"] + 0.01)

    def test_09_end_incident_restores_normal(self):
        call(self.base, "DELETE", "/api/incidents")
        ov = {z["zone_id"]: z for z in call(self.base, "GET", "/api/overview")["zones"]}
        self.assertFalse(ov["mundka"]["under_incident"])
        self.assertLess(ov["mundka"]["aqi"], 300)

    def test_10_bad_input_is_400_not_crash(self):
        for path, body in (("/api/simulate", {"zone_id": "nope", "scenario": "x"}),):
            with self.assertRaises(urllib.error.HTTPError) as cm:
                call(self.base, "POST", path, body)
            self.assertEqual(cm.exception.code, 400)

    def test_11_demo_suggestion(self):
        s = call(self.base, "GET", "/api/demo-suggestion")
        self.assertNotEqual(s["source"], s["target"])


if __name__ == "__main__":
    unittest.main()

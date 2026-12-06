"""SQLite storage. One short-lived connection per call, guarded by a global lock."""
import datetime as dt
import sqlite3
import threading
from contextlib import contextmanager

import config

_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS monitoring_zones(
  zone_id TEXT PRIMARY KEY, name TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL,
  zone_type TEXT NOT NULL, schools INTEGER DEFAULT 0, hospitals INTEGER DEFAULT 0,
  sensitive_facilities_count INTEGER DEFAULT 0, base_pm25 REAL DEFAULT 60);

CREATE TABLE IF NOT EXISTS aqi_telemetry(
  reading_id INTEGER PRIMARY KEY AUTOINCREMENT, zone_id TEXT NOT NULL, timestamp TEXT NOT NULL,
  aqi REAL, pm25 REAL, pm10 REAL, no2 REAL, so2 REAL, co REAL,
  wind_speed REAL, wind_deg REAL, is_simulated INTEGER DEFAULT 0, source TEXT DEFAULT 'live');
CREATE INDEX IF NOT EXISTS idx_tel_zone ON aqi_telemetry(zone_id, reading_id);

CREATE TABLE IF NOT EXISTS plume_forecasts(
  forecast_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, source_zone_id TEXT,
  target_zone_id TEXT, horizon_hrs INTEGER, added_aqi REAL, predicted_aqi REAL,
  risk_score REAL, risk_level TEXT);

CREATE TABLE IF NOT EXISTS dispatch_alerts(
  alert_id INTEGER PRIMARY KEY AUTOINCREMENT, zone_id TEXT, rule_id TEXT, kind TEXT,
  severity TEXT, action_type TEXT, title TEXT, message TEXT, audience TEXT,
  trigger_value REAL, status TEXT DEFAULT 'TRIGGERED', created_at TEXT, updated_at TEXT,
  resolved_at TEXT, is_simulated INTEGER DEFAULT 0);

CREATE TABLE IF NOT EXISTS mitigation_rules(
  rule_id TEXT PRIMARY KEY, name TEXT, kind TEXT, metric TEXT, threshold REAL,
  zone_types TEXT DEFAULT '*', action_type TEXT, severity TEXT, audience TEXT,
  message TEXT, enabled INTEGER DEFAULT 1);

CREATE TABLE IF NOT EXISTS incidents(
  incident_id INTEGER PRIMARY KEY AUTOINCREMENT, zone_id TEXT, scenario TEXT,
  magnitude REAL, started_at TEXT, expires_at TEXT, active INTEGER DEFAULT 1);

CREATE TABLE IF NOT EXISTS events(
  event_id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, text TEXT);
"""

OPEN_STATUSES = ("TRIGGERED", "ACKNOWLEDGED", "DISPATCHED")
ALL_STATUSES = ("TRIGGERED", "ACKNOWLEDGED", "DISPATCHED", "RESOLVED")


def utcnow():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_plus(minutes):
    t = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def conn():
    with _LOCK:
        c = sqlite3.connect(str(config.DB_PATH), timeout=30)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def init():
    with conn() as c:
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        c.executescript(SCHEMA)


# ---------------------------------------------------------------- zones
def sync_zones(zones):
    with conn() as c:
        ids = [z["zone_id"] for z in zones]
        c.execute("DELETE FROM monitoring_zones WHERE zone_id NOT IN (%s)" % ",".join("?" * len(ids)), ids)
        for z in zones:
            c.execute(
                "INSERT INTO monitoring_zones(zone_id,name,lat,lng,zone_type,schools,hospitals,"
                "sensitive_facilities_count,base_pm25) VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(zone_id) DO UPDATE SET name=excluded.name,lat=excluded.lat,lng=excluded.lng,"
                "zone_type=excluded.zone_type,schools=excluded.schools,hospitals=excluded.hospitals,"
                "sensitive_facilities_count=excluded.sensitive_facilities_count,base_pm25=excluded.base_pm25",
                (z["zone_id"], z["name"], z["lat"], z["lng"], z["zone_type"], z.get("schools", 0),
                 z.get("hospitals", 0), z.get("schools", 0) + z.get("hospitals", 0), z.get("base_pm25", 60)))


def get_zones():
    with conn() as c:
        return rows(c.execute("SELECT * FROM monitoring_zones ORDER BY name"))


# ---------------------------------------------------------------- telemetry
READING_COLS = ("zone_id", "timestamp", "aqi", "pm25", "pm10", "no2", "so2", "co",
                "wind_speed", "wind_deg", "is_simulated", "source")


def insert_readings(readings):
    if not readings:
        return
    with conn() as c:
        c.executemany(
            "INSERT INTO aqi_telemetry(%s) VALUES(%s)" % (",".join(READING_COLS), ",".join("?" * len(READING_COLS))),
            [tuple(r.get(k) for k in READING_COLS) for r in readings])


def count_readings(zone_id):
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM aqi_telemetry WHERE zone_id=?", (zone_id,)).fetchone()[0]


def latest_per_zone(base_only=False):
    where = "WHERE source != 'incident'" if base_only else ""
    sql = ("SELECT t.* FROM aqi_telemetry t JOIN (SELECT zone_id, MAX(reading_id) m FROM aqi_telemetry %s "
           "GROUP BY zone_id) x ON t.reading_id = x.m" % where)
    with conn() as c:
        return {r["zone_id"]: r for r in rows(c.execute(sql))}


def history(zone_id, hours=24):
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with conn() as c:
        return rows(c.execute(
            "SELECT timestamp, aqi, pm25, pm10, no2, so2, co, is_simulated, source FROM aqi_telemetry "
            "WHERE zone_id=? AND timestamp>=? ORDER BY timestamp, reading_id", (zone_id, since)))


# ---------------------------------------------------------------- forecasts
def replace_forecasts(forecast):
    now = utcnow()
    with conn() as c:
        c.execute("DELETE FROM plume_forecasts")
        for h, per_zone in forecast.items():
            for z in per_zone.values():
                c.execute(
                    "INSERT INTO plume_forecasts(created_at,source_zone_id,target_zone_id,horizon_hrs,added_aqi,"
                    "predicted_aqi,risk_score,risk_level) VALUES(?,?,?,?,?,?,?,?)",
                    (now, z["top_source"], z["zone_id"], h, z["added_aqi"], z["predicted_aqi"],
                     z["risk_score"], z["risk_level"]))


# ---------------------------------------------------------------- rules
def seed_rules(rules):
    with conn() as c:
        for r in rules:
            c.execute(
                "INSERT OR IGNORE INTO mitigation_rules(rule_id,name,kind,metric,threshold,zone_types,action_type,"
                "severity,audience,message,enabled) VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                (r["rule_id"], r["name"], r["kind"], r["metric"], r["threshold"], r.get("zone_types", "*"),
                 r["action_type"], r["severity"], r.get("audience", ""), r["message"]))


def get_rules():
    with conn() as c:
        return rows(c.execute("SELECT * FROM mitigation_rules ORDER BY rule_id"))


def update_rule(rule_id, threshold=None, enabled=None):
    with conn() as c:
        if threshold is not None:
            c.execute("UPDATE mitigation_rules SET threshold=? WHERE rule_id=?", (float(threshold), rule_id))
        if enabled is not None:
            c.execute("UPDATE mitigation_rules SET enabled=? WHERE rule_id=?", (1 if enabled else 0, rule_id))
        return c.execute("SELECT COUNT(*) FROM mitigation_rules WHERE rule_id=?", (rule_id,)).fetchone()[0] > 0


# ---------------------------------------------------------------- alerts
def open_alert_keys():
    with conn() as c:
        cur = c.execute("SELECT zone_id, rule_id FROM dispatch_alerts WHERE status IN (?,?,?)", OPEN_STATUSES)
        return {(r["zone_id"], r["rule_id"]) for r in cur.fetchall()}


def create_alert(a):
    now = utcnow()
    with conn() as c:
        cur = c.execute(
            "INSERT INTO dispatch_alerts(zone_id,rule_id,kind,severity,action_type,title,message,audience,"
            "trigger_value,status,created_at,updated_at,is_simulated) VALUES(?,?,?,?,?,?,?,?,?,'TRIGGERED',?,?,?)",
            (a["zone_id"], a["rule_id"], a["kind"], a["severity"], a["action_type"], a["title"], a["message"],
             a.get("audience", ""), a.get("trigger_value"), now, now, 1 if a.get("is_simulated") else 0))
        return cur.lastrowid


def list_alerts(status=None, limit=200):
    with conn() as c:
        if status and status != "ALL":
            if status == "OPEN":
                cur = c.execute("SELECT * FROM dispatch_alerts WHERE status IN (?,?,?) ORDER BY alert_id DESC LIMIT ?",
                                OPEN_STATUSES + (limit,))
            else:
                cur = c.execute("SELECT * FROM dispatch_alerts WHERE status=? ORDER BY alert_id DESC LIMIT ?",
                                (status, limit))
        else:
            cur = c.execute("SELECT * FROM dispatch_alerts ORDER BY alert_id DESC LIMIT ?", (limit,))
        return rows(cur)


def set_alert_status(alert_id, status):
    if status not in ALL_STATUSES:
        raise ValueError("Unknown status: %s" % status)
    now = utcnow()
    with conn() as c:
        cur = c.execute("UPDATE dispatch_alerts SET status=?, updated_at=?, resolved_at=? WHERE alert_id=?",
                        (status, now, now if status == "RESOLVED" else None, alert_id))
        if cur.rowcount == 0:
            return None
        return rows(c.execute("SELECT * FROM dispatch_alerts WHERE alert_id=?", (alert_id,)))[0]


def resolve_all_alerts():
    now = utcnow()
    with conn() as c:
        c.execute("UPDATE dispatch_alerts SET status='RESOLVED', updated_at=?, resolved_at=? WHERE status != 'RESOLVED'",
                  (now, now))


# ---------------------------------------------------------------- incidents
def add_incident(zone_id, scenario, magnitude, duration_min):
    with conn() as c:
        cur = c.execute("INSERT INTO incidents(zone_id,scenario,magnitude,started_at,expires_at,active) "
                        "VALUES(?,?,?,?,?,1)", (zone_id, scenario, magnitude, utcnow(), iso_plus(duration_min)))
        return cur.lastrowid


def active_incidents():
    with conn() as c:
        return rows(c.execute("SELECT * FROM incidents WHERE active=1 ORDER BY incident_id"))


def expire_incidents():
    """Deactivate expired incidents; return how many were expired."""
    with conn() as c:
        cur = c.execute("UPDATE incidents SET active=0 WHERE active=1 AND expires_at<=?", (utcnow(),))
        return cur.rowcount


def end_incident(incident_id=None):
    with conn() as c:
        if incident_id is None:
            cur = c.execute("UPDATE incidents SET active=0 WHERE active=1")
        else:
            cur = c.execute("UPDATE incidents SET active=0 WHERE incident_id=? AND active=1", (incident_id,))
        return cur.rowcount


# ---------------------------------------------------------------- events
def add_event(level, text):
    ts = utcnow()
    with conn() as c:
        c.execute("INSERT INTO events(ts,level,text) VALUES(?,?,?)", (ts, level, text))
        c.execute("DELETE FROM events WHERE event_id < (SELECT MAX(event_id) FROM events) - 500")
    return ts


def recent_events(limit=40):
    with conn() as c:
        return rows(c.execute("SELECT ts, level, text FROM events ORDER BY event_id DESC LIMIT ?", (limit,)))

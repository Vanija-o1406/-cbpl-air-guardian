"""AirGuardians - server entry point.   Run:  python app.py   (no pip installs needed)"""
import argparse
import json
import mimetypes
import os
import queue
import re
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import config
import db
import events
import scenarios
from engine import Engine

ENGINE = Engine()


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    server_version = "AirGuardians/1.0"

    # ---- plumbing -----------------------------------------------------
    def log_message(self, fmt, *args):
        if "/api/" in (self.path or "") and "/api/stream" not in self.path:
            sys.stderr.write("  %s %s\n" % (self.command, self.path))

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            raise ApiError(400, "Request body is not valid JSON")

    def _dispatch(self, method):
        url = urlparse(self.path)
        path, q = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if path.startswith("/api/"):
                return self._api(method, path, q)
            if method != "GET":
                raise ApiError(405, "Method not allowed")
            return self._static(path)
        except ApiError as e:
            self._json({"error": str(e)}, e.status)
        except (ValueError, KeyError) as e:
            self._json({"error": "Bad request: %s" % e}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # never kill the server on a bad request
            traceback.print_exc()
            self._json({"error": "Server error: %s" % e}, 500)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # ---- static files -------------------------------------------------
    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (config.STATIC_DIR / rel).resolve()
        if config.STATIC_DIR.resolve() not in target.parents and target != config.STATIC_DIR.resolve():
            raise ApiError(403, "Forbidden")
        if not target.is_file():
            raise ApiError(404, "Not found")
        data = target.read_bytes()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or "javascript" in ctype else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # ---- live event stream (Server-Sent Events) -----------------------
    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        q = events.subscribe()
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15)
                    self.wfile.write(("data: %s\n\n" % json.dumps(msg)).encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            events.unsubscribe(q)

    # ---- REST API -----------------------------------------------------
    def _api(self, method, path, q):
        e = ENGINE
        if path == "/api/stream" and method == "GET":
            return self._stream()
        if path == "/api/health" and method == "GET":
            return self._json({"ok": True, "city": e.city, "status": e.status})
        if path == "/api/overview" and method == "GET":
            return self._json(e.overview())
        if path == "/api/forecast" and method == "GET":
            return self._json(e.forecast_view(int(q.get("horizon", 0))))
        if path == "/api/trends" and method == "GET":
            return self._json(e.trends(q.get("zone_id", ""), int(q.get("hours", 24))))
        if path == "/api/events" and method == "GET":
            return self._json(db.recent_events())
        if path == "/api/refresh" and method == "POST":
            threading.Thread(target=e.poll, daemon=True).start()
            return self._json({"ok": True})
        if path == "/api/scenarios" and method == "GET":
            return self._json([dict(key=k, label=v["label"], description=v["description"])
                               for k, v in scenarios.SCENARIOS.items()])
        if path == "/api/demo-suggestion" and method == "GET":
            return self._json(e.demo_suggestion())

        if path == "/api/simulate" and method == "POST":
            b = self._body()
            inc = e.inject(b.get("zone_id"), b.get("scenario"), b.get("magnitude", 1.0), b.get("duration_min", 60))
            return self._json({"ok": True, "incident_id": inc}, 201)
        if path == "/api/incidents" and method == "GET":
            names = {z["zone_id"]: z["name"] for z in e.zones}
            out = db.active_incidents()
            for i in out:
                i["zone_name"] = names.get(i["zone_id"])
                i["label"] = scenarios.SCENARIOS.get(i["scenario"], {}).get("label", i["scenario"])
            return self._json(out)
        m = re.fullmatch(r"/api/incidents/(\d+)", path)
        if m and method == "DELETE":
            return self._json({"ended": e.end_incident(int(m.group(1)))})
        if path == "/api/incidents" and method == "DELETE":
            return self._json({"ended": e.end_incident(None)})
        if path == "/api/reset-demo" and method == "POST":
            e.reset_demo()
            return self._json({"ok": True})

        if path == "/api/alerts" and method == "GET":
            names = {z["zone_id"]: z["name"] for z in e.zones}
            out = db.list_alerts(q.get("status", "ALL"))
            for a in out:
                a["zone_name"] = names.get(a["zone_id"])
            return self._json(out)
        m = re.fullmatch(r"/api/alerts/(\d+)/status", path)
        if m and method == "POST":
            a = db.set_alert_status(int(m.group(1)), str(self._body().get("status", "")).upper())
            if a is None:
                raise ApiError(404, "Alert not found")
            events.log("info", "Ticket #%d -> %s" % (a["alert_id"], a["status"]))
            events.notify_update()
            return self._json(a)

        if path == "/api/rules" and method == "GET":
            return self._json(db.get_rules())
        m = re.fullmatch(r"/api/rules/([\w-]+)", path)
        if m and method == "PUT":
            b = self._body()
            if not db.update_rule(m.group(1), b.get("threshold"), b.get("enabled")):
                raise ApiError(404, "Rule not found")
            events.log("info", "Rule %s updated" % m.group(1))
            e.recompute()
            return self._json({"ok": True})

        if path == "/api/route" and method == "POST":
            b = self._body()
            return self._json(e.route(b["start"], b["end"], b.get("mode", "walking"), int(b.get("horizon", 0))))
        raise ApiError(404, "Unknown API endpoint")


def worker():
    while True:
        time.sleep(5)
        try:
            ENGINE.tick()
        except Exception:
            traceback.print_exc()


def make_server(host, port):
    for p in range(port, port + 15):
        try:
            srv = ThreadingHTTPServer((host, p), Handler)
            srv.daemon_threads = True
            return srv, p
        except OSError:
            continue
    raise SystemExit("No free port found near %d" % port)


def main():
    ap = argparse.ArgumentParser(description="AirGuardians command centre")
    ap.add_argument("--host", default=None, help="127.0.0.1 (this PC only) or 0.0.0.0 (share on your network)")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--offline", action="store_true", help="use the synthetic feed (no internet)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser automatically")
    args = ap.parse_args()

    if args.offline:
        config.OFFLINE = True
    hosted = "PORT" in os.environ  # cloud hosts set PORT
    host = args.host or ("0.0.0.0" if hosted else "127.0.0.1")
    port = args.port or int(os.environ.get("PORT", "8000"))

    print("AirGuardians starting ...")
    ENGINE.start()
    print("  data source : %s" % ENGINE.status["mode"].upper())
    srv, port = make_server(host, port)
    threading.Thread(target=worker, daemon=True).start()
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    url = "http://%s:%d" % (shown, port)
    print("  open        : %s   (Ctrl+C to stop)" % url)
    if not args.no_browser and not hosted:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()

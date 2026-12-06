# AirGuardians - Urban Air Quality Intelligence, Plume Forecasting & Automated Response

A pure-software command centre: live multi-zone air-quality telemetry, a wind-driven plume
forecaster, an automated dispatch/advisory engine, an incident simulator, and a clean-air route
planner. **No hardware. No pip installs. Only Python 3.8+.**

---------------------------------------------------------------------------------------------
## 1. Quick start (5 minutes)

1. Install Python 3.8 or newer from <https://www.python.org/downloads/>.
   On Windows tick **"Add python.exe to PATH"** in the installer.
2. Open the `airguardians` folder in **VS Code** (File -> Open Folder).
3. Open the terminal (Ctrl + `) and run:

   ```
   python app.py            # Windows may need:  py app.py
   ```
4. Your browser opens at <http://localhost:8000>. Done.

Shortcuts: double-click `run.bat` (Windows) or run `./run.sh` (Mac/Linux).
No internet / bad Wi-Fi? Use `run_offline.bat` or `python app.py --offline`.

The top-right chip shows **LIVE DATA** (Open-Meteo) or **SYNTHETIC DATA** (built-in fallback).
The app switches to synthetic automatically if the live API cannot be reached.

The maps and charts load Leaflet / Chart.js / map tiles from the internet, so the *browser*
needs internet for those even in offline-data mode.

---------------------------------------------------------------------------------------------
## 2. What is where

```
airguardians/
  app.py          web server + REST API + live event stream (entry point)
  engine.py       the brain: polling -> incidents -> forecast -> rules -> tickets
  ingest.py       Module A  live Open-Meteo ingestion + synthetic fallback feed
  scenarios.py    Module A  incident simulator scenarios
  plume.py        Module B  advection-diffusion plume model + risk scoring
  rules.py        Module C  mitigation rules + health advisories
  routing.py      Module D  exposure-weighted clean-air route planner
  db.py           SQLite schema + queries (4 blueprint tables + rules/incidents/events)
  aqi.py geo.py   AQI maths, distance/bearing helpers
  config.py       settings (env-var overridable)
  zones.json      the city + its 10 monitoring zones   <-- edit to change city
  static/         the dashboard (index.html, app.js, style.css)
  tests/          22 automated tests
```

Database tables (SQLite file `airguardians.db`, created automatically):
`monitoring_zones`, `aqi_telemetry`, `plume_forecasts`, `dispatch_alerts` (as in the blueprint)
plus `mitigation_rules`, `incidents`, `events`.

---------------------------------------------------------------------------------------------
## 3. Using it - and the viva demo script

| Viva step (blueprint) | What to do in the app |
|---|---|
| 1. Live telemetry | **Command Overview**: coloured AQI circles, wind arrows, KPI cards, event ticker. Click a zone for pollutant details. |
| 2. Trigger a hazard | **Simulator & Dispatch** -> press **Suggest demo zone** (picks a zone whose downwind neighbour has many schools/hospitals) -> **Inject incident**. The map turns red immediately. |
| 3. Predictive drift | **Plume Forecast** -> click **+3 hr**. Orange plume shapes drift downwind; the risk table shows which sensitive zones get hit. |
| 4. Automated dispatch | **Simulator & Dispatch** -> *Dispatch console* -> filter **Simulated**: mitigation tickets, health advisories and early warnings, each moved through Triggered -> Acknowledged -> Dispatched -> Resolved. |
| 5. Clean routes | **Clean-Route Portal** -> pick two zones (or click the map) -> **Compare routes**: red dashed = shortest, green = least exposure, plus % PM2.5 inhalation saved. |

Tips: **Reset demo** clears incidents and resolves all tickets before you start. Rules can be edited
live (thresholds / on-off) in the *Mitigation rules* table. Real-data conditions can already trigger
tickets - that is the system working, not a bug.

---------------------------------------------------------------------------------------------
## 4. How it works (for your report and viva)

**Data flow:** every 10 min (`AIRGUARDIANS_POLL_SECONDS`) the worker pulls AQI, PM2.5, PM10, NO2, SO2, CO
and wind for every zone -> stores a row in `aqi_telemetry` -> active simulated incidents are overlaid on the
latest real reading -> the plume model recomputes forecasts for +1..+6 h -> the rule engine creates tickets ->
the browser is notified through a Server-Sent-Events stream and redraws.

**Plume model (Module B)** - a screening-level advection-diffusion model:
* Zones whose AQI exceeds the city background (median) act as continuous sources.
* The plume front moves at the source's wind speed, in the direction the wind blows *toward*
  (`wind_deg + 180`, because meteorological wind direction is where the wind comes *from*).
* A target zone only receives pollution once the front has arrived (travel time = distance / wind speed).
* Lateral spread = Briggs-style growth plus a wind-direction uncertainty that grows with time;
  concentration thins with distance and with stronger wind.
* `predicted AQI = current AQI + sum of plume contributions`;
  `risk score = predicted AQI x sensitivity (1 + 0.05 x schools + 0.10 x hospitals, capped at 1.6)`.
  Risk levels: LOW < 100, MODERATE < 150, HIGH < 225, CRITICAL >= 225.

**Rules (Module C)** are data in the database, so they are editable at runtime. Defaults: sprinkler misting
(AQI >= 150), heavy-vehicle diversion (AQI >= 200 in traffic/commercial zones), NO2 restriction, SO2 inspection,
industrial shutdown review, two health-advisory levels, and an early warning when a *forecast* risk score at a
facility-rich zone crosses 180. One open ticket per (zone, rule) - no duplicates.

**Clean-route planner (Module D):** inverse-distance interpolation of PM2.5 over a street grid;
Dijkstra twice - once minimising distance, once minimising `distance x (PM2.5 / city mean)^2`.
Dose = average PM2.5 x breathing rate (1.5 m3/h walking, 3.0 m3/h cycling) x time.

**REST API** (all JSON): `GET /api/overview`, `/api/forecast?horizon=0..6`, `/api/trends?zone_id=`,
`/api/alerts`, `/api/rules`, `/api/incidents`, `/api/scenarios`, `/api/events`, `/api/stream` (live);
`POST /api/simulate`, `/api/route`, `/api/refresh`, `/api/reset-demo`, `/api/alerts/<id>/status`;
`PUT /api/rules/<id>`; `DELETE /api/incidents[/<id>]`.

---------------------------------------------------------------------------------------------
## 5. Differences from the blueprint - be upfront about these

| Blueprint | This build | Why / viva answer |
|---|---|---|
| FastAPI | Python standard-library HTTP server | Zero installs, so it runs anywhere. The API is plain REST/JSON and ports to FastAPI almost line-by-line. |
| WebSockets | Server-Sent Events | One-way server->browser push is all the live ticker needs. |
| React / Next.js, Mapbox, Recharts | Vanilla JS, Leaflet, Chart.js | No build step, nothing to install. |
| PostgreSQL / SQLite | SQLite | Portable; schema is standard SQL. |
| Open-Meteo **and** OpenAQ | Open-Meteo only | Open-Meteo needs no API key. OpenAQ v3 requires a free key (see section 7). |
| "Public station data" | Open-Meteo air-quality data | **Important:** Open-Meteo's air quality is *model-based* (Copernicus CAMS, roughly 11-45 km grid), not ground-station readings. Say "model-derived gridded data". Because the grid is coarse, **all zones of one city show similar live values** - real hotspots will not stand out. The Incident Simulator is what creates the contrasts for the demo; for real hotspots, add OpenAQ station data (section 7). |
| Real street network | Synthetic street grid | The pollution weighting and routing algorithm are real; the roads are simplified (see section 7). |

If your teacher requires the exact stack (FastAPI + React), the modules in `plume.py`, `rules.py`,
`routing.py`, `ingest.py`, `db.py` and `engine.py` are framework-independent and can be reused as-is.

---------------------------------------------------------------------------------------------
## 6. Sharing it with your friend

**Option A - zip (simplest, free, always works).** Send the `airguardians` folder as a zip (delete
`airguardians.db` first so they start clean). Your friend installs Python once, unzips, double-clicks
`run.bat` (or `./run.sh`). Their browser opens the app.

**Option B - a single .exe (no Python needed for the friend).** On a *Windows* PC with Python:
double-click `build_exe.bat`. It produces `dist\AirGuardians.exe` - send that one file. Double-clicking it
starts the app and opens the browser; the database is created next to the .exe. (Build on the same OS
as the target: an exe built on Windows only runs on Windows; use `build_exe.sh` for Mac/Linux.)
Windows SmartScreen may warn "unknown publisher" for unsigned exes - choose *More info -> Run anyway*.
Antivirus tools sometimes flag PyInstaller files; the zip option avoids that.

**Option C - same Wi-Fi.** Start with `python app.py --host 0.0.0.0`, find your PC's IP (`ipconfig`), and your
friend opens `http://YOUR-IP:8000`. Allow Python through the firewall when Windows asks.

**Option D - put it online.** Any host that runs a Python web service works (Render, Railway, PythonAnywhere...).
Start command: `python app.py` - it reads the `PORT` variable automatically and binds to `0.0.0.0`.
No `pip install` step is needed. Free tiers usually reset the disk, so history restarts - fine for a demo.
Don't leave the *Reset demo* / simulator open to the public if you care who can press them (there is no login).

---------------------------------------------------------------------------------------------
## 7. Customising

* **Change the city:** edit `zones.json` (names, lat/lng, `zone_type` = industrial | traffic | commercial | residential,
  schools, hospitals, `base_pm25` for the offline feed). Delete `airguardians.db` and restart.
  Use 8-15 zones spread across the city; the map centres itself.
* **Real schools/hospitals counts:** the numbers shipped are placeholders. Count them per ward from
  OpenStreetMap (Overpass API: `amenity=school`, `amenity=hospital`) and paste them into `zones.json`.
* **Real roads:** replace `Grid` in `routing.py` with a graph from the `osmnx` package (`pip install osmnx`):
  build the graph once, give every edge `cost = length x (PM2.5 at midpoint / mean)^2`, and run
  `networkx.shortest_path`. Keep the `route()` return format and the UI works unchanged.
* **OpenAQ:** register for a free key at openaq.org, then add a fetch function beside `fetch_live()` in
  `ingest.py` and merge it into the reading (the rest of the system only sees the reading dict).
* **Settings** (environment variables): `AIRGUARDIANS_POLL_SECONDS`, `AIRGUARDIANS_OFFLINE=1`,
  `AIRGUARDIANS_DB`, `AIRGUARDIANS_ZONES`, `PORT`. Advisory radius: `HEALTH_ADVISORY_RADIUS_KM` in `config.py`.
* **New scenario:** add an entry to `SCENARIOS` in `scenarios.py` - it appears in the UI automatically.

---------------------------------------------------------------------------------------------
## 8. Known limitations (worth stating in your report)

* The plume model is a screening/teaching model, not a regulatory dispersion model. It assumes the
  current wind persists for the whole forecast window and ignores terrain, buildings and chemistry.
* AQI uses the US EPA scale as delivered by Open-Meteo (not the Indian CPCB scale).
* One reading per zone represents a whole ward, and live Open-Meteo values barely differ between zones of the same city (coarse model grid).
* The live Open-Meteo request format was checked against its documentation, but I could not call the live API from my build environment, so the live path is the one part not run end-to-end before hand-over. If the chip stays on SYNTHETIC DATA with internet on, see Troubleshooting.
* No login / user accounts - run it on trusted networks.

## 9. Troubleshooting

| Problem | Fix |
|---|---|
| `python` not recognised | Use `py app.py`, or reinstall Python with *Add to PATH* ticked. |
| Chip says SYNTHETIC DATA | The live API could not be reached; check internet, then press **Refresh**. The reason is shown when you hover the chip and in the event ticker; also printed in the terminal. |
| Map is grey / blank | The browser needs internet for map tiles and the Leaflet library. |
| "Port in use" | The app automatically tries the next ports (8001, 8002 ...) - read the URL it prints. |
| Want a clean start | Stop the app, delete `airguardians.db`, start again. |
| Tickets everywhere on real data | Real AQI may exceed the thresholds; raise them in *Mitigation rules*, or press **Reset demo**. |

## 10. Tests

```
python -m unittest discover -s tests -v
```
22 tests cover the AQI maths, plume physics (downwind vs upwind, arrival time, wind flip, sensitive-zone
weighting), rules, routing (cleanest route has lower dose), and the full HTTP API end-to-end.

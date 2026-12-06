(() => {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hhmm = iso => new Date(iso).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
const stamp = iso => new Date(iso).toLocaleString([], {day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit'});

async function api(path, method = 'GET', body) {
  const res = await fetch(path, {method, headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined});
  let data = null;
  try { data = await res.json(); } catch (e) { /* ignore */ }
  if (!res.ok) throw new Error((data && data.error) || res.statusText);
  return data;
}
let toastTimer;
function toast(msg, isErr) {
  const t = $('#toast');
  t.textContent = msg; t.className = 'toast show' + (isErr ? ' err' : '');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.className = 'toast', 3500);
}
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

const BANDS = [['Good','#2e9e4f'],['Moderate','#d4b100'],['USG','#f08a00'],['Unhealthy','#d93636'],['Very unhealthy','#8f3f97'],['Hazardous','#7e0023']];
const TILES = 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png';
const ATTR = '&copy; OpenStreetMap contributors &copy; CARTO';

let ov = null, activeTab = 'overview', horizon = 0, ticketFilter = 'OPEN';
const maps = {}, layers = {};

// ------------------------------------------------------------ maps
function makeMap(id) {
  if (maps[id]) return maps[id];
  if (typeof L === 'undefined') {
    $('#' + id).innerHTML = '<p style="padding:20px" class="hint">The map library could not load (it is fetched from the internet). Connect to the internet and reload.</p>';
    return null;
  }
  const c = ov && ov.zones.length ? [ov.zones.reduce((a, z) => a + z.lat, 0) / ov.zones.length, ov.zones.reduce((a, z) => a + z.lng, 0) / ov.zones.length] : [28.63, 77.2];
  const m = L.map(id).setView(c, 11);
  L.tileLayer(TILES, {attribution: ATTR, maxZoom: 18, subdomains: 'abcd'}).addTo(m);
  maps[id] = m; layers[id] = L.layerGroup().addTo(m);
  return m;
}
function windIcon(bearing, speed) {
  return L.divIcon({className: '', iconSize: [26, 26], iconAnchor: [13, 13],
    html: `<div class="wind-arrow" title="Wind blowing toward ${bearing}&deg; at ${speed} m/s" style="transform:rotate(${bearing}deg)">&uarr;</div>`});
}
function labelIcon(text) {
  return L.divIcon({className: '', iconSize: [44, 18], iconAnchor: [22, 9], html: `<div class="aqi-label">${esc(text)}</div>`});
}
function bandColor(aqi) {
  return aqi <= 50 ? BANDS[0][1] : aqi <= 100 ? BANDS[1][1] : aqi <= 150 ? BANDS[2][1] : aqi <= 200 ? BANDS[3][1] : aqi <= 300 ? BANDS[4][1] : BANDS[5][1];
}

// ------------------------------------------------------------ overview
function popupHtml(z) {
  return `<b>${esc(z.name)}</b> <span style="color:${z.color}">AQI ${z.aqi} (${esc(z.band)})</span><br>
    PM2.5 ${z.pm25} &middot; PM10 ${z.pm10} &middot; NO2 ${z.no2}<br>SO2 ${z.so2} &middot; CO ${z.co}<br>
    Wind ${z.wind_speed} m/s toward ${z.downwind_bearing}&deg;<br>Schools ${z.schools} &middot; Hospitals ${z.hospitals}
    ${z.simulated ? '<br><b style="color:#f08a00">contains simulated data</b>' : ''}`;
}
function drawOverview() {
  const m = makeMap('map-overview'); if (!m) return;
  const lg = layers['map-overview']; lg.clearLayers();
  ov.zones.forEach(z => {
    L.circle([z.lat, z.lng], {radius: 2200, color: z.under_incident ? '#fff' : z.color, weight: z.under_incident ? 3 : 2,
      fillColor: z.color, fillOpacity: .45}).bindPopup(popupHtml(z)).bindTooltip(`${z.name}: AQI ${z.aqi}`).addTo(lg);
    L.marker([z.lat, z.lng], {icon: labelIcon(z.aqi), interactive: false}).addTo(lg);
    L.marker([z.lat + 0.022, z.lng], {icon: windIcon(z.downwind_bearing, z.wind_speed), interactive: false}).addTo(lg);
  });
}
function drawKpis() {
  const k = ov.kpi;
  $('#kpi-avg').textContent = k.city_avg_aqi; $('#kpi-avg').style.color = k.city_avg_color;
  $('#kpi-avg-sub').textContent = k.city_avg_band;
  $('#kpi-worst').textContent = k.worst_aqi == null ? '-' : k.worst_aqi; $('#kpi-worst').style.color = k.worst_color || '';
  $('#kpi-worst-sub').textContent = k.worst_zone || '';
  $('#kpi-alerts').textContent = k.active_alerts;
  $('#kpi-alerts-sub').textContent = k.critical_alerts ? k.critical_alerts + ' critical' : 'none critical';
  $('#kpi-inc').textContent = k.active_incidents;
  $('#city-name').textContent = ov.city;
  const chip = $('#mode-chip'), mode = ov.status.mode;
  chip.textContent = mode === 'live' ? 'LIVE DATA' : mode === 'synthetic' ? 'SYNTHETIC DATA' : mode.toUpperCase();
  chip.className = 'chip ' + mode; chip.title = ov.status.note || '';
}
function drawZoneList() {
  const box = $('#zone-list');
  box.innerHTML = [...ov.zones].sort((a, b) => b.aqi - a.aqi).map(z => `
    <div class="zone-row" data-z="${esc(z.zone_id)}">
      <span class="badge" style="background:${z.color}">${z.aqi}</span>
      <span class="nm">${esc(z.name)}${z.under_incident ? '<span class="tag">SIM</span>' : ''}<div class="sub">${esc(z.zone_type)} &middot; wind ${z.wind_speed} m/s &rarr; ${z.downwind_bearing}&deg;</div></span>
      <span class="sub">${esc(z.band.split(' ')[0])}</span></div>`).join('');
  $$('.zone-row', box).forEach(r => r.onclick = () => {
    const z = ov.zones.find(x => x.zone_id === r.dataset.z); const m = maps['map-overview'];
    if (m && z) { m.flyTo([z.lat, z.lng], 12); L.popup().setLatLng([z.lat, z.lng]).setContent(popupHtml(z)).openOn(m); }
  });
}
function buildLegend() {
  $('#legend').innerHTML = BANDS.map(b => `<i style="background:${b[1]}"></i>${b[0]}`).join('');
}
function addTicker(ev, prepend = true) {
  const li = document.createElement('li');
  li.innerHTML = `<span class="t">${hhmm(ev.ts)}</span><span class="${esc(ev.level)}">${esc(ev.text)}</span>`;
  const ul = $('#ticker');
  if (prepend) ul.prepend(li); else ul.append(li);
  while (ul.children.length > 60) ul.lastChild.remove();
}

// ------------------------------------------------------------ forecast
async function loadForecast() {
  const m = makeMap('map-forecast'); if (!m) return;
  const f = await api('/api/forecast?horizon=' + horizon);
  const lg = layers['map-forecast']; lg.clearLayers();
  f.plumes.forEach(p => L.polygon(p.polygon, {color: '#ff7a3d', weight: 1, fillColor: '#ff7a3d', fillOpacity: .22})
    .bindTooltip(`Plume from ${p.source_name} (+${p.excess} AQI above city background), drifting toward ${p.bearing}&deg;`).addTo(lg));
  f.zones.forEach(z => {
    L.circle([z.lat, z.lng], {radius: 2200, color: z.color, weight: 2, fillColor: z.color, fillOpacity: .45})
      .bindTooltip(`${z.name}: predicted AQI ${z.predicted_aqi} (now ${z.current_aqi}, +${z.added_aqi}) - risk ${z.risk_level}`).addTo(lg);
    L.marker([z.lat, z.lng], {icon: labelIcon(z.predicted_aqi), interactive: false}).addTo(lg);
  });
  f.winds.forEach(w => L.marker([w.lat + 0.022, w.lng], {icon: windIcon(w.downwind_bearing, w.wind_speed), interactive: false}).addTo(lg));
  $('#risk-table tbody').innerHTML = f.zones.map(z => `<tr>
    <td>${esc(z.name)}<div class="hint">${z.schools} schools, ${z.hospitals} hospitals</div></td>
    <td><span class="badge" style="background:${z.color}">${z.predicted_aqi}</span>${z.added_aqi > 0 ? `<div class="hint">+${z.added_aqi}</div>` : ''}</td>
    <td class="risk-${z.risk_level}">${z.risk_level}<div class="hint">${z.risk_score}</div></td>
    <td>${z.top_source_name && z.added_aqi > 0 ? esc(z.top_source_name) : '-'}</td></tr>`).join('');
}

let trendChart = null;
async function loadTrend() {
  const box = $('.chart-box');
  if (typeof Chart === 'undefined') { box.innerHTML = '<p class="hint">Chart library could not load (needs internet).</p>'; return; }
  const zid = $('#trend-zone').value; if (!zid) return;
  const t = await api('/api/trends?zone_id=' + encodeURIComponent(zid) + '&hours=24');
  const labels = t.points.map(p => hhmm(p.t));
  const simColors = t.points.map(p => p.simulated ? '#f08a00' : undefined);
  const ds = (label, key, color) => ({label, data: t.points.map(p => p[key]), borderColor: color, backgroundColor: color, tension: .25,
    pointRadius: t.points.length > 80 ? 0 : 2, pointBackgroundColor: simColors.map(c => c || color), borderWidth: 2});
  const data = {labels, datasets: [ds('PM2.5 (ug/m3)', 'pm25', '#38bdf8'), ds('PM10 (ug/m3)', 'pm10', '#a78bfa'), ds('NO2 (ug/m3)', 'no2', '#34d399')]};
  if (!trendChart) {
    trendChart = new Chart($('#trend-chart'), {type: 'line', data, options: {responsive: true, maintainAspectRatio: false, animation: false,
      interaction: {mode: 'index', intersect: false},
      scales: {x: {ticks: {color: '#8fa3ba', maxTicksLimit: 12}, grid: {color: '#26384f'}}, y: {ticks: {color: '#8fa3ba'}, grid: {color: '#26384f'}}},
      plugins: {legend: {labels: {color: '#e6edf5'}}}}});
  } else { trendChart.data = data; trendChart.update(); }
}

// ------------------------------------------------------------ simulator + dispatch
let scenarios = [];
async function loadSimStatic() {
  if (!scenarios.length) {
    scenarios = await api('/api/scenarios');
    $('#sim-scenario').innerHTML = scenarios.map(s => `<option value="${s.key}">${esc(s.label)}</option>`).join('');
    showScenarioDesc();
  }
}
function showScenarioDesc() {
  const s = scenarios.find(x => x.key === $('#sim-scenario').value); $('#sim-desc').textContent = s ? s.description : '';
}
async function loadIncidents() {
  const inc = await api('/api/incidents');
  $('#incident-list').innerHTML = inc.length ? inc.map(i => `<li><span><b>${esc(i.label)}</b> @ ${esc(i.zone_name)} <span class="hint">x${i.magnitude}, until ${hhmm(i.expires_at)}</span></span>
    <button class="btn small" data-end="${i.incident_id}">End</button></li>`).join('') : '<li class="hint">No incidents running.</li>';
  $$('#incident-list [data-end]').forEach(b => b.onclick = guard(async () => { await api('/api/incidents/' + b.dataset.end, 'DELETE'); toast('Incident ended'); await refreshAll(); }));
}
async function loadRules() {
  const rules = await api('/api/rules');
  $('#rules-table tbody').innerHTML = rules.map(r => `<tr>
    <td><input type="checkbox" data-en="${r.rule_id}" ${r.enabled ? 'checked' : ''}></td>
    <td><b>${esc(r.name)}</b><div class="hint">${esc(r.action_type)} &middot; ${esc(r.zone_types)}</div></td>
    <td>${esc(r.metric.replace('forecast_risk_score', 'forecast risk'))}</td>
    <td><input type="number" data-th="${r.rule_id}" value="${r.threshold}"></td>
    <td><button class="btn small" data-save="${r.rule_id}">Save</button></td></tr>`).join('');
  $$('#rules-table [data-save]').forEach(b => b.onclick = guard(async () => {
    const id = b.dataset.save;
    await api('/api/rules/' + id, 'PUT', {threshold: parseFloat($(`[data-th="${id}"]`).value), enabled: $(`[data-en="${id}"]`).checked});
    toast('Rule ' + id + ' saved - thresholds re-evaluated');
  }));
}
const NEXT = {TRIGGERED: ['ACKNOWLEDGED', 'Acknowledge'], ACKNOWLEDGED: ['DISPATCHED', 'Dispatch'], DISPATCHED: ['RESOLVED', 'Resolve']};
async function loadAlerts() {
  let list = await api('/api/alerts?status=' + (ticketFilter === 'SIM' ? 'ALL' : ticketFilter));
  if (ticketFilter === 'SIM') list = list.filter(a => a.is_simulated);
  $('#alerts-table tbody').innerHTML = list.length ? list.map(a => `<tr>
    <td>${a.alert_id}</td><td>${stamp(a.created_at)}</td><td>${esc(a.zone_name)}</td>
    <td><span class="sev ${esc(a.severity)}">${esc(a.severity)}</span></td>
    <td>${esc(a.action_type.replace(/_/g, ' '))}${a.is_simulated ? '<span class="tag">SIM</span>' : ''}</td>
    <td>${esc(a.message)}<div class="hint">To: ${esc(a.audience)}</div></td>
    <td>${esc(a.status)}</td>
    <td>${NEXT[a.status] ? `<button class="btn small" data-id="${a.alert_id}" data-st="${NEXT[a.status][0]}">${NEXT[a.status][1]}</button>` : ''}</td></tr>`).join('')
    : '<tr><td colspan="8" class="hint">No tickets in this view.</td></tr>';
  $$('#alerts-table [data-id]').forEach(b => b.onclick = guard(async () => {
    await api('/api/alerts/' + b.dataset.id + '/status', 'POST', {status: b.dataset.st}); await refreshAll();
  }));
}
async function loadSim() { await loadSimStatic(); await Promise.all([loadIncidents(), loadRules(), loadAlerts()]); }

// ------------------------------------------------------------ route
const pts = {a: null, b: null}, markers = {};
function setPoint(which, latlng, fromSelect) {
  const m = makeMap('map-route'); if (!m) return;
  pts[which] = {lat: latlng.lat, lng: latlng.lng};
  if (markers[which]) markers[which].remove();
  markers[which] = L.marker([latlng.lat, latlng.lng], {icon: L.divIcon({className: '', iconSize: [26, 26], iconAnchor: [13, 13],
    html: `<div class="pin">${which === 'a' ? 'A' : 'B'}</div>`})}).addTo(m);
  if (!fromSelect) $(which === 'a' ? '#route-from' : '#route-to').value = '';
}
function zoneLatLng(id) { const z = ov.zones.find(x => x.zone_id === id); return z ? {lat: z.lat, lng: z.lng} : null; }
function initRoute() {
  const m = makeMap('map-route'); if (!m || m._ready) return; m._ready = true;
  const opts = '<option value="">- point on map -</option>' + ov.zones.map(z => `<option value="${esc(z.zone_id)}">${esc(z.name)}</option>`).join('');
  $('#route-from').innerHTML = opts; $('#route-to').innerHTML = opts;
  const ids = ov.zones.map(z => z.zone_id);
  $('#route-from').value = ids.includes('dwarka') ? 'dwarka' : ids[0];
  $('#route-to').value = ids.includes('anand-vihar') ? 'anand-vihar' : ids[ids.length - 1];
  setPoint('a', zoneLatLng($('#route-from').value), true); setPoint('b', zoneLatLng($('#route-to').value), true);
  $('#route-from').onchange = e => e.target.value && setPoint('a', zoneLatLng(e.target.value), true);
  $('#route-to').onchange = e => e.target.value && setPoint('b', zoneLatLng(e.target.value), true);
  m.on('click', e => { if (!pts.a || (pts.a && pts.b && !m._pickB)) { setPoint('a', e.latlng); m._pickB = true; if (markers.b) { markers.b.remove(); markers.b = null; } pts.b = null; $('#route-to').value = ''; }
    else { setPoint('b', e.latlng); m._pickB = false; } });
  drawRouteContext();
}
function drawRouteContext() {
  const m = maps['map-route']; if (!m) return;
  if (!layers.ctx) layers.ctx = L.layerGroup().addTo(m);
  layers.ctx.clearLayers();
  ov.zones.forEach(z => L.circle([z.lat, z.lng], {radius: 2200, color: z.color, weight: 1, fillColor: z.color, fillOpacity: .25, interactive: false}).addTo(layers.ctx));
  ov.zones.forEach(z => L.marker([z.lat, z.lng], {icon: labelIcon(z.aqi), interactive: false}).addTo(layers.ctx));
}
const doRoute = guard(async () => {
  if (!pts.a || !pts.b) throw new Error('Pick a start and a destination first');
  const r = await api('/api/route', 'POST', {start: pts.a, end: pts.b, mode: $('#route-mode').value, horizon: parseInt($('#route-h').value, 10)});
  const m = maps['map-route'];
  if (!layers.routes) layers.routes = L.layerGroup().addTo(m);
  layers.routes.clearLayers();
  const s = L.polyline(r.shortest.coords, {color: '#ef4444', weight: 4, dashArray: '8 8'}).addTo(layers.routes);
  const c = L.polyline(r.cleanest.coords, {color: '#22c55e', weight: 5}).addTo(layers.routes);
  m.fitBounds(L.featureGroup([s, c]).getBounds().pad(0.2));
  const row = (a, b, c2) => `<div class="stat ${c2}"><span class="hint">${a}</span><b>${b}</b></div>`;
  $('#route-result').innerHTML = `<h3>Route comparison</h3>
    <div class="hint">Estimated PM2.5 inhalation saved by taking the cleaner route</div>
    <div class="big-green">${r.pm25_reduction_pct}%</div>
    <div class="stat-grid">
      ${row('Shortest route', r.shortest.distance_km + ' km &middot; ' + r.shortest.duration_min + ' min', 'red')}
      ${row('Cleanest route', r.cleanest.distance_km + ' km &middot; ' + r.cleanest.duration_min + ' min', 'green')}
      ${row('Avg PM2.5 (shortest)', r.shortest.avg_pm25 + ' ug/m3', 'red')}
      ${row('Avg PM2.5 (cleanest)', r.cleanest.avg_pm25 + ' ug/m3', 'green')}
      ${row('Inhaled dose (shortest)', r.shortest.dose_ug + ' ug', 'red')}
      ${row('Inhaled dose (cleanest)', r.cleanest.dose_ug + ' ug', 'green')}
    </div>
    <p class="hint">Red dashed = shortest. Green = lowest exposure. Dose = average PM2.5 &times; breathing rate &times; time (${esc(r.mode)}). Routes run on a simplified street grid, not real roads.</p>`;
});

// ------------------------------------------------------------ refresh + wiring
let refreshing = false, again = false;
async function refreshAll() {
  if (refreshing) { again = true; return; }
  refreshing = true;
  try {
    ov = await api('/api/overview');
    drawKpis(); drawOverview(); drawZoneList();
    if (maps['map-route']) drawRouteContext();
    if (activeTab === 'forecast') { await loadForecast(); await loadTrend(); }
    if (activeTab === 'sim') await loadSim();
  } catch (e) { toast(e.message, true); }
  refreshing = false;
  if (again) { again = false; refreshAll(); }
}
let refreshTimer;
const scheduleRefresh = () => { clearTimeout(refreshTimer); refreshTimer = setTimeout(refreshAll, 350); };

function showTab(name) {
  activeTab = name;
  $$('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
  $$('.panel').forEach(p => p.classList.toggle('active', p.id === 'tab-' + name));
  const mapId = {overview: 'map-overview', forecast: 'map-forecast', route: 'map-route'}[name];
  if (mapId) { makeMap(mapId); setTimeout(() => maps[mapId] && maps[mapId].invalidateSize(), 60); }
  if (name === 'forecast') guard(async () => { await loadForecast(); await loadTrend(); })();
  if (name === 'sim') guard(loadSim)();
  if (name === 'route') initRoute();
}

function connectStream() {
  const dot = $('#live-dot');
  const es = new EventSource('/api/stream');
  es.onopen = () => dot.classList.add('on');
  es.onerror = () => dot.classList.remove('on');
  es.onmessage = m => {
    const d = JSON.parse(m.data);
    if (d.type === 'event') addTicker(d); else if (d.type === 'update') scheduleRefresh();
  };
}

async function init() {
  buildLegend();
  $$('.tab').forEach(t => t.onclick = () => showTab(t.dataset.tab));
  $('#btn-refresh').onclick = guard(async () => { await api('/api/refresh', 'POST'); toast('Fetching fresh data ...'); });
  $$('#horizon-seg button').forEach(b => b.onclick = guard(async () => {
    $$('#horizon-seg button').forEach(x => x.classList.toggle('active', x === b)); horizon = parseInt(b.dataset.h, 10); await loadForecast();
  }));
  $('#trend-zone').onchange = guard(loadTrend);
  $$('#ticket-filter button').forEach(b => b.onclick = guard(async () => {
    $$('#ticket-filter button').forEach(x => x.classList.toggle('active', x === b)); ticketFilter = b.dataset.f; await loadAlerts();
  }));
  $('#sim-scenario').onchange = showScenarioDesc;
  $('#sim-mag').oninput = e => $('#sim-mag-out').textContent = parseFloat(e.target.value).toFixed(1) + 'x';
  $('#btn-inject').onclick = guard(async () => {
    await api('/api/simulate', 'POST', {zone_id: $('#sim-zone').value, scenario: $('#sim-scenario').value,
      magnitude: parseFloat($('#sim-mag').value), duration_min: parseInt($('#sim-dur').value, 10)});
    toast('Incident injected - watch the map and dispatch console'); await refreshAll();
  });
  $('#btn-suggest').onclick = guard(async () => {
    const s = await api('/api/demo-suggestion');
    $('#sim-zone').value = s.source;
    $('#sim-suggest').textContent = `Try a spike at ${s.source_name}: the wind carries it toward ${s.target_name} (about +${s.added_aqi_3h} AQI there within 3 h for a 250-AQI spike). Then open Plume Forecast and slide to +3 hr.`;
  });
  $('#btn-clear-inc').onclick = guard(async () => { await api('/api/incidents', 'DELETE'); toast('All incidents ended'); await refreshAll(); });
  $('#btn-reset').onclick = guard(async () => { await api('/api/reset-demo', 'POST'); toast('Demo reset'); await refreshAll(); });
  $('#btn-route').onclick = doRoute;

  ov = await api('/api/overview');
  const zopts = ov.zones.map(z => `<option value="${esc(z.zone_id)}">${esc(z.name)}</option>`).join('');
  $('#sim-zone').innerHTML = zopts; $('#trend-zone').innerHTML = zopts;
  drawKpis(); drawOverview(); drawZoneList();
  (await api('/api/events')).reverse().forEach(e => addTicker(e, true));
  connectStream();
}
init().catch(e => toast('Could not reach the AirGuardians server: ' + e.message, true));
})();

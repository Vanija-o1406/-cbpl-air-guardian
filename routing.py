"""Module D - exposure-weighted (clean-air) route planner.

IMPORTANT: this uses a synthetic street GRID laid over the city's bounding box, not the real
road network.  The pollution field is interpolated (inverse-distance weighting) from the zone
readings.  Shortest route = minimise distance.  Cleanest route = minimise distance x
(PM2.5 / city mean) ^ weight.  To use real roads, replace Grid with an OSMnx graph (see README).
"""
import heapq
import math

from geo import haversine_m

SPEEDS_KMH = {"walking": 5.0, "cycling": 15.0}
# Approximate minute ventilation in m3/hour (light activity / cycling) used for the dose estimate.
VENTILATION_M3_H = {"walking": 1.5, "cycling": 3.0}


class Grid:
    def __init__(self, zones, nx=70, ny=70, margin=0.15):
        lats = [z["lat"] for z in zones]
        lngs = [z["lng"] for z in zones]
        dlat = max(max(lats) - min(lats), 0.05)
        dlng = max(max(lngs) - min(lngs), 0.05)
        self.lat0, self.lat1 = min(lats) - margin * dlat, max(lats) + margin * dlat
        self.lng0, self.lng1 = min(lngs) - margin * dlng, max(lngs) + margin * dlng
        self.nx, self.ny = nx, ny
        mid = (self.lat0 + self.lat1) / 2.0
        self.m_per_lat = 111320.0
        self.m_per_lng = 111320.0 * math.cos(math.radians(mid))
        self.step_lat = (self.lat1 - self.lat0) / (ny - 1)
        self.step_lng = (self.lng1 - self.lng0) / (nx - 1)
        dy = self.step_lat * self.m_per_lat
        dx = self.step_lng * self.m_per_lng
        self._moves = [(di, dj, math.hypot(di * dy, dj * dx))
                       for di in (-1, 0, 1) for dj in (-1, 0, 1) if (di, dj) != (0, 0)]
        self._nbrs = [None] * (nx * ny)
        self.zones = zones

    def latlng(self, k):
        i, j = divmod(k, self.nx)
        return self.lat0 + i * self.step_lat, self.lng0 + j * self.step_lng

    def snap(self, lat, lng):
        # allow a small tolerance outside the box, then clamp
        if not (self.lat0 - 0.05 <= lat <= self.lat1 + 0.05 and self.lng0 - 0.05 <= lng <= self.lng1 + 0.05):
            raise ValueError("Point is outside the monitored city area")
        i = round((lat - self.lat0) / self.step_lat)
        j = round((lng - self.lng0) / self.step_lng)
        i = min(max(i, 0), self.ny - 1)
        j = min(max(j, 0), self.nx - 1)
        return i * self.nx + j

    def neighbors(self, k):
        n = self._nbrs[k]
        if n is None:
            i, j = divmod(k, self.nx)
            n = []
            for di, dj, d in self._moves:
                ni, nj = i + di, j + dj
                if 0 <= ni < self.ny and 0 <= nj < self.nx:
                    n.append((ni * self.nx + nj, d))
            self._nbrs[k] = n
        return n

    def field(self, zone_values):
        """Inverse-distance-weighted PM2.5 at every node. zone_values: {zone_id: value}."""
        pts = [(z["lat"], z["lng"], zone_values[z["zone_id"]]) for z in self.zones if z["zone_id"] in zone_values]
        out = [0.0] * (self.nx * self.ny)
        for k in range(len(out)):
            lat, lng = self.latlng(k)
            num = den = 0.0
            for plat, plng, v in pts:
                d = haversine_m(lat, lng, plat, plng)
                w = 1.0 / (d * d + 1500.0 ** 2)
                num += w * v
                den += w
            out[k] = num / den
        return out

    def _dijkstra(self, s, t, edge_cost):
        dist = {s: 0.0}
        prev = {}
        heap = [(0.0, s)]
        while heap:
            d, u = heapq.heappop(heap)
            if u == t:
                break
            if d > dist.get(u, float("inf")):
                continue
            for v, length in self.neighbors(u):
                nd = d + edge_cost(u, v, length)
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(heap, (nd, v))
        path = [t]
        while path[-1] != s:
            path.append(prev[path[-1]])
        return path[::-1]

    def _stats(self, path, conc, mode, start, end):
        total = exposure = 0.0
        for a, b in zip(path, path[1:]):
            la, lb = self.latlng(a), self.latlng(b)
            d = haversine_m(la[0], la[1], lb[0], lb[1])
            total += d
            exposure += d * (conc[a] + conc[b]) / 2.0
        # add the short hops from the real start/end to their snapped grid nodes
        for p, k in ((start, path[0]), (end, path[-1])):
            q = self.latlng(k)
            d = haversine_m(p[0], p[1], q[0], q[1])
            total += d
            exposure += d * conc[k]
        avg = exposure / total if total > 0 else conc[path[0]]
        hours = (total / 1000.0) / SPEEDS_KMH[mode]
        dose = avg * VENTILATION_M3_H[mode] * hours
        coords = [list(start)] + [list(self.latlng(k)) for k in path] + [list(end)]
        return {"coords": coords, "distance_km": round(total / 1000.0, 2),
                "duration_min": round(hours * 60.0, 1), "avg_pm25": round(avg, 1),
                "dose_ug": round(dose, 1)}

    def route(self, start, end, conc, mode="walking", weight=2.0):
        if mode not in SPEEDS_KMH:
            raise ValueError("mode must be walking or cycling")
        s, t = self.snap(*start), self.snap(*end)
        ref = sum(conc) / len(conc)
        shortest = self._dijkstra(s, t, lambda u, v, d: d)
        clean = self._dijkstra(
            s, t, lambda u, v, d: d * (max(1.0, (conc[u] + conc[v]) / 2.0) / ref) ** weight)
        a = self._stats(shortest, conc, mode, start, end)
        b = self._stats(clean, conc, mode, start, end)
        reduction = 0.0
        if a["dose_ug"] > 0:
            reduction = max(0.0, 100.0 * (a["dose_ug"] - b["dose_ug"]) / a["dose_ug"])
        return {"shortest": a, "cleanest": b, "pm25_reduction_pct": round(reduction, 1), "mode": mode}

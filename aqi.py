"""AQI maths (US EPA breakpoints) and display bands."""

PM25_BP = [(0.0, 9.0, 0, 50), (9.1, 35.4, 51, 100), (35.5, 55.4, 101, 150),
           (55.5, 125.4, 151, 200), (125.5, 225.4, 201, 300), (225.5, 325.4, 301, 500)]
PM10_BP = [(0, 54, 0, 50), (55, 154, 51, 100), (155, 254, 101, 150), (255, 354, 151, 200),
           (355, 424, 201, 300), (425, 504, 301, 400), (505, 604, 401, 500)]


def _sub_index(conc, breakpoints):
    if conc is None:
        return None
    conc = max(0.0, float(conc))
    for lo, hi, ilo, ihi in breakpoints:
        if conc <= hi:
            conc = max(conc, lo)
            return ilo + (ihi - ilo) * (conc - lo) / (hi - lo)
    return 500.0


def aqi_from_pollutants(pm25=None, pm10=None):
    subs = [s for s in (_sub_index(pm25, PM25_BP), _sub_index(pm10, PM10_BP)) if s is not None]
    return int(round(max(subs))) if subs else None


BANDS = [
    (50, "Good", "#2e9e4f"),
    (100, "Moderate", "#d4b100"),
    (150, "Unhealthy for sensitive groups", "#f08a00"),
    (200, "Unhealthy", "#d93636"),
    (300, "Very unhealthy", "#8f3f97"),
    (10 ** 9, "Hazardous", "#7e0023"),
]


def band(aqi):
    for limit, label, color in BANDS:
        if aqi <= limit:
            return label, color
    return BANDS[-1][1], BANDS[-1][2]


def risk_level(score):
    """Risk level from the sensitivity-weighted score (AQI x facility multiplier)."""
    if score < 100:
        return "LOW"
    if score < 150:
        return "MODERATE"
    if score < 225:
        return "HIGH"
    return "CRITICAL"

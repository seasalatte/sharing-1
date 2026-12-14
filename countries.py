"""Country data for the globe and the sign-up form."""
import json
import os

from common import haversine_km

# Countries where we already have hospital data (red markers) and planned ones (blue markers)
AVAILABLE_DESTINATIONS = ["MY"]
PLANNED_DESTINATIONS = ["JP", "KR", "TH", "VN", "SG", "ID", "AU", "IN", "TR"]
DEFAULT_USER_COUNTRY = "TW"

_countries = None


def load_countries():
    """List of {"c": ISO code, "n": name, "lat": .., "lon": ..}, sorted by name."""
    global _countries
    if _countries is None:
        path = os.path.join(os.path.dirname(__file__), "static", "data", "countries.json")
        with open(path, encoding="utf-8") as f:
            _countries = json.load(f)
    return _countries


def country_by_code(code):
    code = (code or "").upper()
    return next((c for c in load_countries() if c["c"] == code), None)


def globe_config(user_country_code):
    """Everything globe.js needs, with coordinates already looked up."""
    def pack(code):
        c = country_by_code(code)
        return {"code": c["c"], "name": c["n"], "lat": c["lat"], "lon": c["lon"]} if c else None

    user = pack(user_country_code) or pack(DEFAULT_USER_COUNTRY)
    return {
        "user": user,
        "available": [m for m in (pack(c) for c in AVAILABLE_DESTINATIONS) if m],
        "planned": [m for m in (pack(c) for c in PLANNED_DESTINATIONS) if m],
    }


# A small city airport is replaced by the main international hub of the same city
HUB_PREFERENCE = {"TSA": "TPE"}   # Taipei Songshan -> Taiwan Taoyuan


def preferred_order(codes):
    """Put the main hub first when the nearest airport is a secondary one."""
    if codes and codes[0] in HUB_PREFERENCE and HUB_PREFERENCE[codes[0]] in codes:
        hub = HUB_PREFERENCE[codes[0]]
        return [hub] + [c for c in codes if c != hub]
    return list(codes)


def nearest_international_airports(cur, lat, lon, n=4):
    """IATA codes of the n international airports closest to a point (hub preference applied)."""
    cur.execute("SELECT id, latitude, longitude FROM airports "
                "WHERE category = 'international' AND latitude IS NOT NULL AND longitude IS NOT NULL")
    rows = sorted(cur.fetchall(), key=lambda r: haversine_km(lat, lon, float(r[1]), float(r[2])))
    return preferred_order([r[0] for r in rows[:n]])


def nearest_international_airport(cur, lat, lon):
    """The default departure airport for a point (None if there are no airports)."""
    codes = nearest_international_airports(cur, lat, lon, 4)
    return codes[0] if codes else None

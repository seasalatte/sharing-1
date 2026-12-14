"""Flight search through SerpApi's Google Flights engine.

All provider-specific code lives in this file, so switching to another
provider later only means rewriting search_flights() and get_booking_options().

Set FLIGHTS_MOCK=1 in .env to use fake data (no SerpApi searches are spent).
"""
import datetime as dt
import os
import time
import urllib.parse
import zlib

import requests

SERPAPI_URL = "https://serpapi.com/search.json"
CACHE_TTL = 3600  # seconds; identical searches within an hour cost nothing
_cache = {}


class FlightError(Exception):
    """An error whose message is safe to show to the user."""


def currency():
    return os.environ.get("FLIGHTS_CURRENCY", "TWD")


def mock_enabled():
    return os.environ.get("FLIGHTS_MOCK") == "1"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _cache_get(key):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    _cache.pop(key, None)
    return None


def _cache_set(key, value):
    if len(_cache) > 300:  # simple size guard
        _cache.clear()
    _cache[key] = (time.time(), value)


def google_flights_url(origin, dest, depart, ret=None):
    """A Google Flights page for this search (used as a fallback link)."""
    query = f"Flights from {origin} to {dest} on {depart}"
    query += f" through {ret}" if ret else " one way"
    return "https://www.google.com/travel/flights?" + urllib.parse.urlencode(
        {"q": query, "curr": currency()})


def _serpapi_get(params):
    key = os.environ.get("SERPAPI_KEY")
    if not key:
        raise FlightError("SERPAPI_KEY is missing in .env (or set FLIGHTS_MOCK=1 to test with fake data).")

    try:
        res = requests.get(SERPAPI_URL, params={**params, "api_key": key}, timeout=30)
    except requests.RequestException as err:
        print("SerpApi request failed:", err)
        raise FlightError("Could not reach the flight service. Please try again.")

    try:
        data = res.json()
    except ValueError:
        raise FlightError("The flight service sent an unexpected response.")

    message = str(data.get("error", ""))
    if message and "hasn't returned any results" in message:
        return {}  # no flights for this search: not an error
    if res.status_code != 200 or message:
        print("SerpApi error:", res.status_code, message)
        if res.status_code == 429 or "limit" in message.lower():
            raise FlightError("The flight search limit has been reached. Please try again later.")
        raise FlightError("The flight service returned an error. Please try again.")
    return data


# ---------------------------------------------------------------------------
# Normalising SerpApi's response into one simple shape for the front end
# ---------------------------------------------------------------------------
def _useful_extensions(extensions):
    """Real SerpApi extensions also repeat the legroom and a per-leg CO2 line,
    which we already show elsewhere, so drop those."""
    keep = []
    for text in extensions or []:
        low = str(text).lower()
        if "legroom" in low or "carbon emissions" in low:
            continue
        keep.append(str(text))
    return keep[:5]


def _normalize_flight(item, is_best):
    segments = item.get("flights") or []
    if not segments or item.get("price") is None:
        return None

    layovers = item.get("layovers") or []
    total = item.get("total_duration")
    if total is None:
        total = sum(s.get("duration", 0) for s in segments) + sum(l.get("duration", 0) for l in layovers)

    airlines = []
    for s in segments:
        name = s.get("airline")
        if name and name not in airlines:
            airlines.append(name)

    carbon = item.get("carbon_emissions") or {}
    grams = carbon.get("this_flight")
    carbon_kg = round(grams / 1000) if isinstance(grams, (int, float)) else None

    first, last = segments[0], segments[-1]
    return {
        "price": item["price"],
        "total_duration": total,
        "stops": len(segments) - 1,
        "airlines": airlines,
        "airline_logo": item.get("airline_logo") or first.get("airline_logo") or "",
        "departure": {"airport": first.get("departure_airport", {}).get("id", ""),
                      "time": first.get("departure_airport", {}).get("time", "")},
        "arrival": {"airport": last.get("arrival_airport", {}).get("id", ""),
                    "time": last.get("arrival_airport", {}).get("time", "")},
        "segments": [{
            "airline": s.get("airline", ""),
            "flight_number": s.get("flight_number", ""),
            "from": s.get("departure_airport", {}).get("id", ""),
            "to": s.get("arrival_airport", {}).get("id", ""),
            "departs": s.get("departure_airport", {}).get("time", ""),
            "arrives": s.get("arrival_airport", {}).get("time", ""),
            "duration": s.get("duration", 0),
            "from_name": s.get("departure_airport", {}).get("name", ""),
            "to_name": s.get("arrival_airport", {}).get("name", ""),
            "airplane": s.get("airplane", ""),
            "travel_class": s.get("travel_class", ""),
            "legroom": s.get("legroom", ""),
            "extensions": _useful_extensions(s.get("extensions")),
            "often_delayed": bool(s.get("often_delayed_by_over_30_min")),
        } for s in segments],
        "layovers": [{"id": l.get("id", ""), "name": l.get("name", ""),
                      "duration": l.get("duration", 0), "overnight": bool(l.get("overnight"))}
                     for l in layovers],
        "carbon_kg": carbon_kg,
        "booking_token": item.get("booking_token"),      # one-way flights
        "departure_token": item.get("departure_token"),  # round trips (return leg is chosen later)
        "is_best": is_best,
    }


def _normalize_booking(option):
    together = option.get("together") or {}
    request_info = together.get("booking_request") or {}
    url = request_info.get("url") or ""
    if not url.startswith("https://") or together.get("price") is None:
        return None
    return {
        "seller": together.get("book_with") or "Seller",
        "title": together.get("option_title") or "",
        "price": together["price"],
        "url": url,
        "post_data": request_info.get("post_data") or "",  # Google's redirect is a POST form
    }


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------
def search_flights(origin, dest, depart, ret, adults):
    """Return {"flights": [...], "google_flights_url": str, "cached": bool}."""
    key = ("search", origin, dest, depart, ret or "", adults, currency(), mock_enabled())
    cached = _cache_get(key)
    if cached:
        return {**cached, "cached": True}

    if mock_enabled():
        result = _mock_search(origin, dest, depart, ret)
    else:
        params = {
            "engine": "google_flights",
            "departure_id": origin,
            "arrival_id": dest,
            "outbound_date": depart,
            "type": 1 if ret else 2,   # 1 = round trip, 2 = one way
            "adults": adults,
            "currency": currency(),
            "hl": "en",
            "gl": os.environ.get("FLIGHTS_COUNTRY", "tw"),
        }
        if ret:
            params["return_date"] = ret
        data = _serpapi_get(params)

        flights = []
        for group, best in (("best_flights", True), ("other_flights", False)):
            for item in data.get(group, []) or []:
                flight = _normalize_flight(item, best)
                if flight:
                    flights.append(flight)

        url = (data.get("search_metadata") or {}).get("google_flights_url") \
            or google_flights_url(origin, dest, depart, ret)
        result = {"flights": flights, "google_flights_url": url}

    result["cached"] = False
    _cache_set(key, result)
    return result


def get_booking_options(booking_token, origin, dest, depart, adults):
    """Sellers (airline sites, travel agencies) for one chosen one-way flight."""
    key = ("booking", booking_token, currency(), mock_enabled())
    cached = _cache_get(key)
    if cached:
        return cached

    if mock_enabled():
        url = google_flights_url(origin, dest, depart)
        options = [
            {"seller": "Airline (demo)", "title": "Economy", "price": 0, "url": url, "post_data": ""},
            {"seller": "Demo Travel Agency", "title": "Economy", "price": 0, "url": url, "post_data": ""},
        ]
    else:
        data = _serpapi_get({
            "engine": "google_flights",
            "booking_token": booking_token,
            "departure_id": origin,
            "arrival_id": dest,
            "outbound_date": depart,
            "type": 2,
            "adults": adults,
            "currency": currency(),
            "hl": "en",
            "gl": os.environ.get("FLIGHTS_COUNTRY", "tw"),
        })
        options = [o for o in (_normalize_booking(x) for x in data.get("booking_options", []) or []) if o]
        options.sort(key=lambda o: o["price"])

    _cache_set(key, options)
    return options


# ---------------------------------------------------------------------------
# Mock data (FLIGHTS_MOCK=1): lets you build and demo the UI for free
# ---------------------------------------------------------------------------
def _mock_search(origin, dest, depart, ret):
    seed = zlib.crc32(f"{origin}-{dest}".encode())
    base_minutes = 150 + seed % 540
    base_price = 3000 + seed % 7000
    midnight = dt.datetime.fromisoformat(depart)
    fmt = "%Y-%m-%d %H:%M"

    carriers = [  # name, code, stops, price factor, departure minute of day
        ("China Airlines", "CI", 0, 1.15, 8 * 60 + 30),
        ("EVA Air", "BR", 0, 1.20, 10 * 60),
        ("Malaysia Airlines", "MH", 0, 1.10, 13 * 60 + 15),
        ("AirAsia", "AK", 0, 0.70, 6 * 60 + 45),
        ("Scoot", "TR", 1, 0.65, 15 * 60),
        ("Batik Air", "OD", 1, 0.60, 21 * 60 + 5),
        ("Cathay Pacific", "CX", 1, 0.95, 7 * 60 + 10),
        ("Singapore Airlines", "SQ", 1, 1.30, 11 * 60 + 20),
    ]

    flights = []
    for i, (name, code, stops, factor, dep_minute) in enumerate(carriers):
        depart_at = midnight + dt.timedelta(minutes=dep_minute)
        price = int(round(base_price * factor * (1.8 if ret else 1) / 10) * 10)

        if stops == 0:
            legs = [(origin, dest, base_minutes)]
            layovers = []
        else:
            fly = int(base_minutes * 1.3)
            first_leg = fly // 2
            legs = [(origin, "HKG", first_leg), ("HKG", dest, fly - first_leg)]
            layovers = [{"id": "HKG", "name": "Hong Kong International Airport",
                         "duration": 95, "overnight": False}]

        segments, clock = [], depart_at
        for n, (a, b, minutes) in enumerate(legs):
            arrive = clock + dt.timedelta(minutes=minutes)
            segments.append({"airline": name, "flight_number": f"{code} {100 + i * 7 + n}",
                             "from": a, "to": b, "departs": clock.strftime(fmt),
                             "arrives": arrive.strftime(fmt), "duration": minutes,
                             "from_name": f"{a} airport", "to_name": f"{b} airport",
                             "airplane": "Boeing 737-800" if n == 0 else "Airbus A330",
                             "travel_class": "Economy", "legroom": "31 in",
                             "extensions": ["Wi-Fi for a fee", "In-seat power"],
                             "often_delayed": i == 5})
            clock = arrive + dt.timedelta(minutes=95 if n == 0 and stops else 0)

        total = sum(s["duration"] for s in segments) + sum(l["duration"] for l in layovers)
        flights.append({
            "price": price,
            "total_duration": total,
            "stops": stops,
            "airlines": [name],
            "airline_logo": "",
            "departure": {"airport": origin, "time": segments[0]["departs"]},
            "arrival": {"airport": dest, "time": segments[-1]["arrives"]},
            "segments": segments,
            "layovers": layovers,
            "carbon_kg": 120 + i * 15,
            "booking_token": None if ret else f"mock-token-{origin}-{dest}-{i}",
            "departure_token": f"mock-departure-{i}" if ret else None,
            "is_best": i < 2,
        })

    return {"flights": flights, "google_flights_url": google_flights_url(origin, dest, depart, ret)}

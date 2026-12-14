import os
import re
from datetime import date, timedelta

from dotenv import load_dotenv
from psycopg2 import OperationalError
from flask import Flask, abort, jsonify, render_template, request, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

# Load secrets from the .env file BEFORE importing our own modules
load_dotenv()

from admin import admin_bp  # noqa: E402
from auth import (auth_bp, current_user, ensure_users_table, get_user_profile,  # noqa: E402
                  login_required, login_required_api)
from common import (RateLimiter, csrf_token, csrf_valid, get_db_connection,  # noqa: E402
                    haversine_km, to_float, to_int)
from countries import (country_by_code, globe_config, nearest_international_airports,  # noqa: E402
                       preferred_order)
from history import (ensure_history_tables, get_recent_flights, get_recent_searches,  # noqa: E402
                     history_bp, record_flight_search, record_search, record_view,
                     recommend_for_user, search_label, time_ago)
from hospitals import BASE_SELECT, GROUP_BY, fetch_top_hospitals, row_to_hospital  # noqa: E402
from flights import (FlightError, currency as flight_currency, get_booking_options,  # noqa: E402
                     mock_enabled, search_flights)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY")
if not app.secret_key:
    raise RuntimeError("SECRET_KEY is missing. Copy .env.example to .env and fill it in.")

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",   # set COOKIE_SECURE=1 once the site uses HTTPS
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),   # visitors stay logged in for a week
)

# On a host such as Render the site sits behind a proxy. Without this, every visitor would
# look like the same IP address to the login lock-out and the rate limits.
if os.environ.get("BEHIND_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

app.register_blueprint(admin_bp)   # 後台: everything under /admin (see admin.py)
app.register_blueprint(auth_bp)    # /login, /register, /logout (see auth.py)
app.register_blueprint(history_bp) # /history (see history.py)
app.add_template_filter(time_ago, "time_ago")

try:
    ensure_users_table()
    ensure_history_tables()
except Exception as err:  # the site still starts; sign-up just won't work until the DB is reachable
    print("Could not create the users table:", err)


# ---------------------------------------------------------------------------
# Flight / airport settings
# ---------------------------------------------------------------------------
DEFAULT_ORIGIN = os.environ.get("DEFAULT_ORIGIN_AIRPORT", "TPE").upper()
FALLBACK_DEST = "KUL"                 # used when a hospital has no airport in the DB
DEST_OVERRIDES = {"SZB": "KUL"}       # Subang has few international routes; KLIA is the usual gateway
IATA_RE = re.compile(r"^[A-Z]{3}$")
flight_limiter = RateLimiter(20, 600)  # flight requests per logged-in user per 10 minutes


# ---------------------------------------------------------------------------
# Security: CSRF for every POST (the admin panel has its own check) + friendly errors
# ---------------------------------------------------------------------------
@app.context_processor
def inject_globals():
    return {"current_user": current_user(), "csrf_token": csrf_token}


@app.before_request
def check_csrf():
    if request.method == "POST" and request.blueprint != "admin":
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        if not csrf_valid(sent):
            abort(400, "Your session expired. Please go back, reload the page and try again.")


@app.errorhandler(400)
def bad_request(err):
    return render_template("error.html", title="Something went wrong",
                           message=getattr(err, "description", "Bad request.")), 400


@app.errorhandler(OperationalError)
def database_unreachable(err):
    print("Database connection problem:", err)
    return render_template(
        "error.html", title="The database is not reachable",
        message="We could not reach the database right now. Please try again in a minute. "
                "(Site owner: a free Supabase project pauses after a week without activity. "
                "Open it in the Supabase dashboard to wake it up.)"), 503


@app.errorhandler(404)
def not_found(err):
    return render_template("error.html", title="Page not found",
                           message="We couldn't find the page you were looking for."), 404


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def clean_dates(depart_raw, return_raw):
    """Validate travel dates. Returns (depart, return) as ISO strings, '' when missing/invalid."""
    depart = parse_date(depart_raw)
    if not depart or depart < date.today():
        return "", ""
    ret = parse_date(return_raw)
    if not ret or ret < depart:
        ret = None
    return depart.isoformat(), (ret.isoformat() if ret else "")


def airport_dict(row):
    """row = (id, name, city, country, latitude, longitude)"""
    return {
        "id": row[0], "name": row[1], "city": row[2] or "", "country": row[3],
        "lat": float(row[4]) if row[4] is not None else None,
        "lon": float(row[5]) if row[5] is not None else None,
    }


def airports_by_codes(cur, codes):
    """Airport info for the given IATA codes, in the same order."""
    codes = [c for c in codes if c]
    if not codes:
        return []
    cur.execute(
        "SELECT id, name, city, iso_country, latitude, longitude FROM airports WHERE id = ANY(%s)",
        (codes,))
    found = {r[0]: airport_dict(r) for r in cur.fetchall()}
    return [found[c] for c in codes if c in found]


def build_destination_options(cur, hospital_name):
    """Suggested arrival airports for a hospital. The first one is the default."""
    cur.execute(
        """
        SELECT nearest_international_airport_id, nearest_airport_id
        FROM malaysia_output
        WHERE LOWER(TRIM(hospital)) = LOWER(TRIM(%s))
        LIMIT 1
        """,
        (hospital_name,),
    )
    nearest_intl, nearest_any = cur.fetchone() or (None, None)
    default = DEST_OVERRIDES.get(nearest_intl, nearest_intl) or FALLBACK_DEST

    codes = []
    for code in (default, nearest_intl, FALLBACK_DEST, nearest_any):
        if code and code not in codes:
            codes.append(code)
    return airports_by_codes(cur, codes)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    user = current_user()
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        hospitals = fetch_top_hospitals(cur, "w_score", 10 if user else 5)
        cur.execute("SELECT DISTINCT city FROM hospitals WHERE city IS NOT NULL ORDER BY city")
        db_cities = [r[0] for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()

    # Users with history start on "For you"; everyone else on "Recommended"
    default_sort = "w_score"
    if user:
        for_you = recommend_for_user(user["id"], 10)
        if for_you:
            hospitals, default_sort = for_you, "for_you"

    return render_template(
        "index.html",
        title="Home",
        hospitals=hospitals,
        default_sort=default_sort,
        db_cities=db_cities,
        globe=globe_config(user["country"] if user else None),
    )


@app.route("/fragment/top-hospitals")
def fragment_top_hospitals():
    """The recommendation list on the home page, re-rendered when the sort dropdown changes."""
    sort = request.args.get("sort", "w_score")
    user = current_user()
    note = None

    if sort == "for_you":
        hospitals = recommend_for_user(user["id"], 10) if user else []
        if hospitals:
            return render_template("partials/_hospital_list.html", hospitals=hospitals)
        note = ("Open a few hospitals and this list will start to match your interests. "
                "For now, here are the recommended ones." if user else None)
        sort = "w_score"

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        hospitals = fetch_top_hospitals(cur, sort, 10)
    finally:
        cur.close()
        conn.close()
    return render_template("partials/_hospital_list.html", hospitals=hospitals, note=note)


@app.route("/search")
def search_hospitals():
    q = request.args.get("q", "").strip()[:100]
    city_filter = request.args.get("city", "").strip().lower()
    category_2 = request.args.get("category_2", "").strip().lower()
    sort_by = request.args.get("sort_by", "w_score").strip()
    if sort_by not in ("w_score", "popularity", "top_rated"):
        sort_by = "w_score"
    jci_only = request.args.get("jci_only") == "on"

    # Travel dates are not a filter: they are passed on to the hospital page
    depart_date, return_date = clean_dates(
        request.args.get("depart_date"), request.args.get("return_date"))

    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1

    per_page = 10

    # WHERE filters rows before grouping; HAVING filters after grouping,
    # so a hospital keeps ALL its majors even when filtering by one specialty or a text search.
    where = ["m.hospital IS NOT NULL"]
    where_params = []
    having = []
    having_params = []

    if city_filter:
        where.append("LOWER(m.city) = LOWER(%s)")
        where_params.append(city_filter)
    if category_2:
        having.append("BOOL_OR(LOWER(m.major) = LOWER(%s))")
        having_params.append(category_2)
    if jci_only:
        having.append("BOOL_OR(j.hospital IS NOT NULL)")
    if q:
        having.append("BOOL_OR(m.hospital ILIKE %s OR m.major ILIKE %s OR m.city ILIKE %s "
                      "OR COALESCE(o.address, '') ILIKE %s)")
        having_params.extend([f"%{q}%"] * 4)

    sql = BASE_SELECT + " WHERE " + " AND ".join(where) + GROUP_BY
    if having:
        sql += " HAVING " + " AND ".join(having)

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT DISTINCT city FROM hospitals WHERE city IS NOT NULL ORDER BY city")
        db_city_options = [r[0] for r in cur.fetchall()]

        cur.execute("SELECT DISTINCT major FROM hospitals WHERE major IS NOT NULL ORDER BY major")
        db_spec2_options = [r[0] for r in cur.fetchall()]

        # Params order must match the SQL: WHERE first, then HAVING
        cur.execute(sql, tuple(where_params + having_params))
        all_hospitals = [row_to_hospital(r) for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()

    if sort_by == "top_rated":
        all_hospitals.sort(
            key=lambda h: (to_float(h["rating"]), to_int(h["reviews_count"])), reverse=True)
    elif sort_by == "popularity":
        all_hospitals.sort(
            key=lambda h: (to_int(h["reviews_count"]), to_float(h["rating"])), reverse=True)
    else:  # w_score (Recommended)
        all_hospitals.sort(key=lambda h: to_float(h["w_score"]), reverse=True)

    total_hospitals = len(all_hospitals)
    total_pages = max(1, (total_hospitals + per_page - 1) // per_page)
    page = min(page, total_pages)

    start = (page - 1) * per_page
    hospitals_paginated = all_hospitals[start:start + per_page]

    # History (logged-in users only; page 1 only, so paging doesn't fill it up)
    user = current_user()
    recent_searches = []
    if user:
        if page == 1:
            record_search(user["id"], q, city_filter, category_2, jci_only)
        for s in get_recent_searches(user["id"], 5):
            recent_searches.append({
                "label": search_label(s),
                "url": url_for("search_hospitals", q=s["q"] or None, city=s["city"] or None,
                               category_2=s["specialty"] or None, jci_only="on" if s["jci_only"] else None),
            })

    return render_template(
        "search.html",
        title="Find Medical Providers",
        recent_searches=recent_searches,
        hospitals=hospitals_paginated,
        total_hospitals=total_hospitals,
        db_city_options=db_city_options,
        db_spec2_options=db_spec2_options,
        q=q,
        selected_city=city_filter,
        selected_category_2=category_2,
        selected_sort=sort_by,
        jci_only=jci_only,
        depart_date=depart_date,
        return_date=return_date,
        today=date.today().isoformat(),
        current_page=page,
        total_pages=total_pages,
        page_range=range(1, total_pages + 1),
    )


@app.route("/hospital/<path:hospital_name>")
@login_required
def hospital_detail_route(hospital_name):
    user = current_user()
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            BASE_SELECT
            + " WHERE LOWER(TRIM(m.hospital)) = LOWER(TRIM(%s)) "
            + GROUP_BY,
            (hospital_name,),
        )
        row = cur.fetchone()

        dest_options, origin_options, origin_default, user_location = [], [], None, None
        recent_flights = []
        if row:
            dest_options = build_destination_options(cur, hospital_name)

            # Saved at sign-up, so the flight panel and the map don't have to work these out again
            profile = get_user_profile(cur, user["id"]) or {}
            has_location = profile.get("lat") is not None and profile.get("lon") is not None
            if has_location:
                user_location = {"lat": float(profile["lat"]), "lon": float(profile["lon"])}
                ref = (user_location["lat"], user_location["lon"])
            else:
                country = country_by_code(profile.get("country"))
                ref = (country["lat"], country["lon"]) if country else None

            # Saved airport first, then the other airports nearest to the user (quick-pick buttons)
            nearby = nearest_international_airports(cur, ref[0], ref[1], 4) if ref else []
            saved = profile.get("airport") or (nearby[0] if nearby else DEFAULT_ORIGIN)
            codes = preferred_order([saved] + [c for c in nearby if c != saved])
            origin_options = airports_by_codes(cur, codes) or airports_by_codes(cur, [DEFAULT_ORIGIN])
            origin_default = origin_options[0] if origin_options else None

            # Recent flight searches, as buttons that fill in the form (nothing is searched automatically)
            raw = get_recent_flights(user["id"], 12)
            codes = list({c for f in raw for c in (f["origin"].strip(), f["destination"].strip())})
            known = {a["id"]: a for a in airports_by_codes(cur, codes)}
            seen_routes = set()
            for f in raw:
                o, d = known.get(f["origin"].strip()), known.get(f["destination"].strip())
                key = (f["origin"], f["destination"], f["depart"], f["ret"])
                if o and d and key not in seen_routes:
                    seen_routes.add(key)
                    recent_flights.append({"origin": o, "dest": d, "depart": f["depart"],
                                           "ret": f["ret"], "adults": f["adults"]})
            recent_flights = recent_flights[:5]
    finally:
        cur.close()
        conn.close()

    if not row:
        return render_template(
            "error.html",
            title="Hospital not found",
            message="We couldn't find that hospital.",
        ), 404

    hospital = row_to_hospital(row)
    hospital["city"] = hospital["city"] or "Malaysia"
    hospital["majors"] = hospital["majors"] or "General"
    hospital["address"] = hospital["address"] or hospital["city"] or hospital["name"]
    hospital["rating"] = hospital["rating"] or 0.0
    hospital["reviews_count"] = hospital["reviews_count"] or 0

    prefill_depart, prefill_return = clean_dates(
        request.args.get("depart_date"), request.args.get("return_date"))

    record_view(user["id"], hospital["name"])   # history

    return render_template(
        "hospital_detail.html",
        recent_flights=recent_flights,
        title=hospital["name"],
        hospital=hospital,
        dest_options=dest_options,
        origin_default=origin_default,
        origin_options=origin_options,
        user_location=user_location,
        prefill_depart=prefill_depart,
        prefill_return=prefill_return,
        today=date.today().isoformat(),
    )


# ---------------------------------------------------------------------------
# APIs: search suggestions and airports
# ---------------------------------------------------------------------------
@app.route("/api/suggest")
def api_suggest():
    """Navbar search box: hospitals, specialties and cities that match what was typed."""
    query = request.args.get("q", "").strip()[:100]
    if len(query) < 2:
        return jsonify({"hospitals": [], "specialties": [], "cities": []})
    like = f"%{query}%"

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT hospital, MIN(city) FROM hospitals WHERE hospital ILIKE %s "
            "GROUP BY hospital ORDER BY hospital LIMIT 5", (like,))
        hospitals = [{"name": r[0], "city": r[1] or ""} for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT major FROM hospitals WHERE major ILIKE %s ORDER BY major LIMIT 3", (like,))
        specialties = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT city FROM hospitals WHERE city ILIKE %s ORDER BY city LIMIT 3", (like,))
        cities = [r[0] for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()

    return jsonify({"hospitals": hospitals, "specialties": specialties, "cities": cities})


@app.route("/api/airports")
def api_airports():
    """Airport search for the pickers. Optional ?countries=MY,SG limits the countries."""
    query = request.args.get("q", "").strip()
    if len(query) < 2:
        return jsonify([])

    countries = [c.strip().upper() for c in request.args.get("countries", "").split(",") if c.strip()]
    like = f"%{query}%"

    sql = """
        SELECT id, name, city, iso_country, latitude, longitude
        FROM airports
        WHERE category = 'international'
          AND (id ILIKE %s OR name ILIKE %s OR city ILIKE %s)
    """
    params = [like, like, like]
    if countries:
        sql += " AND iso_country = ANY(%s)"
        params.append(countries)
    sql += " ORDER BY (UPPER(id) = UPPER(%s)) DESC, name LIMIT 8"   # exact code match first
    params.append(query)

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(sql, tuple(params))
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()

    return jsonify([airport_dict(r) for r in rows])


@app.route("/api/nearest-airports")
def api_nearest_airports():
    """The 4 international airports closest to the given position."""
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        return jsonify([])

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT id, name, city, iso_country, latitude, longitude FROM airports WHERE category = 'international'")
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()

    rows.sort(key=lambda r: haversine_km(lat, lon, float(r[4]), float(r[5])))
    return jsonify([airport_dict(r) for r in rows[:4]])


# ---------------------------------------------------------------------------
# APIs: flights (SerpApi, see flights.py). Login required: every search costs a credit.
# ---------------------------------------------------------------------------
@app.route("/api/flights/search", methods=["POST"])
@login_required_api
def api_flights_search():
    if not flight_limiter.hit(f"user-{current_user()['id']}"):
        return jsonify({"error": "Too many searches. Please wait a few minutes and try again."}), 429

    data = request.get_json(silent=True) or {}
    origin = str(data.get("origin", "")).upper()
    destination = str(data.get("destination", "")).upper()
    if not (IATA_RE.match(origin) and IATA_RE.match(destination)):
        return jsonify({"error": "Please choose both airports from the list."}), 400
    if origin == destination:
        return jsonify({"error": "The departure and arrival airports must be different."}), 400

    depart, ret = clean_dates(data.get("depart_date"), data.get("return_date"))
    if not depart:
        return jsonify({"error": "Please choose a departure date (today or later)."}), 400
    if data.get("return_date") and not ret:
        return jsonify({"error": "The return date can't be before the departure date."}), 400

    adults = min(max(to_int(data.get("adults"), 1), 1), 6)

    try:
        result = search_flights(origin, destination, depart, ret or None, adults)
    except FlightError as err:
        return jsonify({"error": str(err)}), 502

    record_flight_search(current_user()["id"], str(data.get("hospital", ""))[:200],
                         origin, destination, depart, ret, adults)   # history

    return jsonify({
        "flights": result["flights"],
        "google_flights_url": result["google_flights_url"],
        "currency": flight_currency(),
        "round_trip": bool(ret),
        "mock": mock_enabled(),
        "cached": result["cached"],
    })


@app.route("/api/flights/booking", methods=["POST"])
@login_required_api
def api_flights_booking():
    if not flight_limiter.hit(f"user-{current_user()['id']}"):
        return jsonify({"error": "Too many requests. Please wait a few minutes and try again."}), 429

    data = request.get_json(silent=True) or {}
    token = data.get("booking_token")
    origin = str(data.get("origin", "")).upper()
    destination = str(data.get("destination", "")).upper()
    depart, _ = clean_dates(data.get("depart_date"), None)

    if (not isinstance(token, str) or not 1 <= len(token) <= 5000
            or not IATA_RE.match(origin) or not IATA_RE.match(destination) or not depart):
        return jsonify({"error": "Invalid booking request."}), 400

    adults = min(max(to_int(data.get("adults"), 1), 1), 6)

    try:
        options = get_booking_options(token, origin, destination, depart, adults)
    except FlightError as err:
        return jsonify({"error": str(err)}), 502

    return jsonify({"options": options, "currency": flight_currency()})


@app.route("/healthz")
def healthz():
    """For the host's health check. Deliberately light: it does not touch the database."""
    return "ok", 200


@app.route("/error")
def error_route():
    message = request.args.get("message", "An unknown error occurred")
    return render_template("error.html", title="System Error", message=message)


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", host="127.0.0.1", port=5000)

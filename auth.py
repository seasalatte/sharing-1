"""Visitor accounts: sign up, log in, log out.

Accounts live in the PostgreSQL `users` table (created automatically at startup).
Passwords are stored only as hashes. Usernames and emails are unique, ignoring case.
"""
import re
from functools import wraps

import requests
from flask import (Blueprint, flash, jsonify, redirect, render_template, request,
                   session, url_for)
from psycopg2 import errors as pg_errors
from werkzeug.security import check_password_hash, generate_password_hash

from common import RateLimiter, get_db_connection, safe_redirect_target
from countries import (DEFAULT_USER_COUNTRY, country_by_code, load_countries,
                       nearest_international_airport)

auth_bp = Blueprint("auth", __name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
NOMINATIM = "https://nominatim.openstreetmap.org"
NOMINATIM_HEADERS = {"User-Agent": "MedicalTourismProject/1.0 (student project)"}

login_failures = RateLimiter(5, 600)     # 5 wrong passwords per 10 minutes per network
signup_limiter = RateLimiter(10, 3600)   # 10 sign-ups per hour per network
geocode_limiter = RateLimiter(15, 600)   # pin button / address lookups

# Compared against when a username doesn't exist, so a wrong username and a wrong
# password take about the same time to answer.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def ensure_users_table():
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id                 SERIAL PRIMARY KEY,
                username           TEXT NOT NULL,
                email              TEXT NOT NULL,
                password_hash      TEXT NOT NULL,
                country_code       CHAR(2) NOT NULL,
                address            TEXT,
                latitude           DOUBLE PRECISION,
                longitude          DOUBLE PRECISION,
                nearest_airport_id TEXT,
                created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_username_key ON users (LOWER(username))")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_email_key ON users (LOWER(email))")
        conn.commit()
    finally:
        cur.close()
        conn.close()


def get_user_profile(cur, user_id):
    """Saved details used to pre-fill the flight search and the map."""
    cur.execute(
        "SELECT country_code, address, latitude, longitude, nearest_airport_id FROM users WHERE id = %s",
        (user_id,))
    row = cur.fetchone()
    if not row:
        return None
    return {"country": row[0], "address": row[1], "lat": row[2], "lon": row[3], "airport": row[4]}


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------
def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    return {"id": user_id, "username": session.get("username", ""), "country": session.get("country", "")}


def _start_session(user_id, username, country):
    session["user_id"] = user_id
    session["username"] = username
    session["country"] = country
    session.permanent = True
    session.pop("csrf", None)   # fresh form token after logging in


def login_required(view):
    """For pages: send visitors to the login page, then back here."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            flash("Please log in to view this page.", "info")
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


def login_required_api(view):
    """For fetch() endpoints: answer with JSON instead of redirecting."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            return jsonify({"error": "Please log in to use this feature."}), 401
        return view(*args, **kwargs)
    return wrapped


# ---------------------------------------------------------------------------
# Location helpers (optional address on the sign-up form)
# ---------------------------------------------------------------------------
def geocode_address(address, country_code):
    """Best-effort address -> (lat, lon). Returns None on any problem; sign-up never fails because of it."""
    try:
        res = requests.get(
            f"{NOMINATIM}/search",
            params={"q": address, "format": "json", "limit": 1, "countrycodes": country_code.lower()},
            headers=NOMINATIM_HEADERS, timeout=4)
        data = res.json()
        if data:
            return float(data[0]["lat"]), float(data[0]["lon"])
    except (requests.RequestException, ValueError, KeyError, IndexError):
        pass
    return None


@auth_bp.route("/api/reverse-geocode")
def reverse_geocode():
    """The pin button on the sign-up form: coordinates -> readable address + country."""
    if not geocode_limiter.hit(request.remote_addr):
        return jsonify({"error": "Too many lookups. Please wait a few minutes."}), 429
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid location."}), 400
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify({"error": "Invalid location."}), 400

    try:
        res = requests.get(
            f"{NOMINATIM}/reverse",
            params={"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 17, "addressdetails": 1},
            headers=NOMINATIM_HEADERS, timeout=8)
        data = res.json()
    except (requests.RequestException, ValueError):
        return jsonify({"error": "The address service is not available right now."}), 502

    if not data or "display_name" not in data:
        return jsonify({"error": "No address found for this location."}), 404
    code = (data.get("address") or {}).get("country_code", "").upper()
    return jsonify({"address": data["display_name"], "country_code": code or None,
                    "lat": lat, "lon": lon})


# ---------------------------------------------------------------------------
# Sign up
# ---------------------------------------------------------------------------
FIELDS = ["username", "email", "country", "address", "latitude", "longitude"]


def validate_registration(form):
    """Returns (clean values, errors by field)."""
    errors = {}
    username = form.get("username", "").strip()
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")
    confirm = form.get("confirm_password", "")
    country = form.get("country", "").strip().upper()
    address = form.get("address", "").strip()[:300]

    if not USERNAME_RE.match(username):
        errors["username"] = "Use 3–20 letters, numbers or underscores."
    if not EMAIL_RE.match(email) or len(email) > 254:
        errors["email"] = "Please enter a valid email address."
    if len(password) < 8:
        errors["password"] = "Use at least 8 characters."
    elif len(password) > 128:
        errors["password"] = "That password is too long (128 characters at most)."
    elif username and password.lower() == username.lower():
        errors["password"] = "The password can't be the same as the username."
    if "password" not in errors and password != confirm:
        errors["confirm_password"] = "The two passwords don't match."
    if not country_by_code(country):
        errors["country"] = "Please choose your country."

    lat = lon = None
    if address:
        try:
            lat, lon = float(form.get("latitude", "")), float(form.get("longitude", ""))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                lat = lon = None
        except ValueError:
            lat = lon = None

    return ({"username": username, "email": email, "password": password, "country": country,
             "address": address, "lat": lat, "lon": lon}, errors)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("index"))

    next_url = safe_redirect_target(request.values.get("next"), "")
    values = {f: "" for f in FIELDS}
    values["country"] = DEFAULT_USER_COUNTRY
    errors = {}

    if request.method == "POST":
        values = {f: request.form.get(f, "") for f in FIELDS}
        clean, errors = validate_registration(request.form)

        if not errors and not signup_limiter.hit(request.remote_addr):
            errors["form"] = "Too many sign-ups from this network. Please try again later."

        if not errors:
            conn = get_db_connection()
            cur = conn.cursor()
            try:
                # Friendly duplicate messages (the unique indexes still guard against races)
                cur.execute("SELECT 1 FROM users WHERE LOWER(username) = LOWER(%s)", (clean["username"],))
                if cur.fetchone():
                    errors["username"] = "That username is already taken."
                cur.execute("SELECT 1 FROM users WHERE LOWER(email) = LOWER(%s)", (clean["email"],))
                if cur.fetchone():
                    errors["email"] = "An account with this email already exists."

                if not errors:
                    precise = (clean["lat"], clean["lon"]) if clean["lat"] is not None else None
                    if precise is None and clean["address"]:
                        precise = geocode_address(clean["address"], clean["country"])

                    # Departure airport: from the address if we have it, otherwise the country's main city
                    ref = precise or (country_by_code(clean["country"])["lat"],
                                      country_by_code(clean["country"])["lon"])
                    airport = nearest_international_airport(cur, ref[0], ref[1])

                    try:
                        cur.execute(
                            """INSERT INTO users (username, email, password_hash, country_code, address,
                                                  latitude, longitude, nearest_airport_id)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                            (clean["username"], clean["email"], generate_password_hash(clean["password"]),
                             clean["country"], clean["address"] or None,
                             precise[0] if precise else None, precise[1] if precise else None, airport))
                        user_id = cur.fetchone()[0]
                        conn.commit()
                    except pg_errors.UniqueViolation as err:
                        conn.rollback()
                        constraint = getattr(err.diag, "constraint_name", "") or ""
                        errors["email" if "email" in constraint else "username"] = (
                            "An account with this email already exists." if "email" in constraint
                            else "That username is already taken.")
                    else:
                        _start_session(user_id, clean["username"], clean["country"])
                        flash(f"Welcome, {clean['username']}!", "success")
                        return redirect(next_url or url_for("index"))
            finally:
                cur.close()
                conn.close()

    return render_template("register.html", countries=load_countries(), values=values,
                           errors=errors, next_url=next_url)


# ---------------------------------------------------------------------------
# Log in / log out
# ---------------------------------------------------------------------------
@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("index"))

    next_url = safe_redirect_target(request.values.get("next"), "")
    error = None
    username = ""

    if request.method == "POST":
        ip = request.remote_addr
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if login_failures.blocked(ip):
            error = "Too many failed attempts. Please wait 10 minutes."
        else:
            conn = get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT id, username, password_hash, country_code FROM users "
                            "WHERE LOWER(username) = LOWER(%s)", (username,))
                row = cur.fetchone()
            finally:
                cur.close()
                conn.close()

            valid = check_password_hash(row[2] if row else _DUMMY_HASH, password)
            if row and valid:
                _start_session(row[0], row[1], row[3])
                return redirect(next_url or url_for("index"))
            login_failures.record(ip)
            error = "Wrong username or password."

    return render_template("login.html", error=error, username=username, next_url=next_url)


@auth_bp.route("/logout", methods=["POST"])
def logout():
    for key in ("user_id", "username", "country"):
        session.pop(key, None)
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))

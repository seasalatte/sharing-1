"""後台 (admin panel) for the medical tourism site.

Everything lives under /admin and needs a login. The admin account is NOT stored
in the database: its username and password hash come from .env
(see make_admin_password.py).
"""
import hmac
import os
import secrets
import time
from collections import defaultdict, deque
from functools import wraps

import requests
from flask import (Blueprint, abort, flash, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash

from common import get_db_connection, haversine_km

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

PER_PAGE = 15

# Fixed SQL snippets for the list filters (user input is never put into the SQL text)
FILTERS = {
    "all": ("", "All hospitals"),
    "no_coords": ("AND (o.latitude IS NULL OR o.longitude IS NULL)", "Missing coordinates"),
    "no_airport": ("AND o.nearest_international_airport_id IS NULL", "Missing airport"),
    "no_pic": ("AND (o.picurl IS NULL OR o.picurl = '')", "Missing picture"),
    "jci": ("AND EXISTS (SELECT 1 FROM jci_hospitals j "
            "WHERE LOWER(TRIM(j.hospital)) = LOWER(TRIM(o.hospital)))", "JCI accredited"),
}


# ---------------------------------------------------------------------------
# Security: login, session, CSRF
# ---------------------------------------------------------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@admin_bp.context_processor
def inject_helpers():
    return {"csrf_token": csrf_token}


@admin_bp.before_request
def check_csrf():
    """Every POST must carry the token that was put in the page."""
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf", "")
        if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
            abort(400, "Invalid or expired form. Please go back, reload the page and try again.")


ADMIN_SESSION_SECONDS = 2 * 60 * 60   # admins are logged out after 2 hours


def is_admin_session():
    """The admin flag lives in the same cookie as visitor logins, so it carries its own expiry."""
    if session.get("is_admin") and time.time() - session.get("admin_at", 0) < ADMIN_SESSION_SECONDS:
        return True
    session.pop("is_admin", None)
    session.pop("admin_at", None)
    return False


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_admin_session():
            return redirect(url_for("admin.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


def safe_next(target, default):
    """Only allow redirects back into the admin area (no open redirects)."""
    if target and target.startswith("/admin") and not target.startswith("//"):
        return target
    return default


_failed_logins = defaultdict(deque)


def too_many_failures(ip, limit=5, window=600):
    now = time.time()
    attempts = _failed_logins[ip]
    while attempts and now - attempts[0] > window:
        attempts.popleft()
    return len(attempts) >= limit


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    if is_admin_session():
        return redirect(url_for("admin.dashboard"))

    error = None
    configured = bool(os.environ.get("ADMIN_PASSWORD_HASH"))
    if not configured:
        error = "Admin login is not set up yet. Run make_admin_password.py and add the result to .env."

    if request.method == "POST" and configured:
        ip = request.remote_addr
        if too_many_failures(ip):
            error = "Too many failed attempts. Please wait 10 minutes."
        else:
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            user_ok = hmac.compare_digest(
                username.encode(), os.environ.get("ADMIN_USERNAME", "admin").encode())
            pass_ok = check_password_hash(os.environ["ADMIN_PASSWORD_HASH"], password)
            if user_ok and pass_ok:
                session.pop("csrf", None)      # keep any visitor login; just rotate the form token
                session["is_admin"] = True
                session["admin_at"] = time.time()
                session.permanent = True
                return redirect(safe_next(request.args.get("next"), url_for("admin.dashboard")))
            _failed_logins[ip].append(time.time())
            error = "Wrong username or password."

    return render_template("admin/login.html", error=error)


@admin_bp.route("/logout", methods=["POST"])
def logout():
    session.pop("is_admin", None)
    session.pop("admin_at", None)
    flash("You have been logged out of the admin panel.", "success")
    return redirect(url_for("admin.login"))


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@admin_bp.route("/")
@login_required
def dashboard():
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT COUNT(*),
                   COUNT(*) FILTER (WHERE latitude IS NULL OR longitude IS NULL),
                   COUNT(*) FILTER (WHERE nearest_international_airport_id IS NULL),
                   COUNT(*) FILTER (WHERE picurl IS NULL OR picurl = '')
            FROM malaysia_output
        """)
        total, no_coords, no_airport, no_pic = cur.fetchone()
        cur.execute("SELECT COUNT(DISTINCT LOWER(TRIM(hospital))) FROM jci_hospitals")
        jci = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM airports")
        airports = cur.fetchone()[0]
    finally:
        cur.close()
        conn.close()

    stats = {"total": total, "no_coords": no_coords, "no_airport": no_airport,
             "no_pic": no_pic, "jci": jci, "airports": airports}
    return render_template("admin/dashboard.html", stats=stats)


# ---------------------------------------------------------------------------
# Hospital list
# ---------------------------------------------------------------------------
@admin_bp.route("/hospitals")
@login_required
def hospitals():
    q = request.args.get("q", "").strip()
    filter_key = request.args.get("filter", "all")
    if filter_key not in FILTERS:
        filter_key = "all"
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1

    where = "WHERE 1=1 " + FILTERS[filter_key][0]
    params = []
    if q:
        where += " AND o.hospital ILIKE %s"
        params.append(f"%{q}%")

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(f"SELECT COUNT(*) FROM malaysia_output o {where}", params)
        total = cur.fetchone()[0]
        pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
        page = min(page, pages)

        cur.execute(
            f"""
            SELECT o.hospital,
                   (SELECT MIN(h.city) FROM hospitals h WHERE LOWER(TRIM(h.hospital)) = LOWER(TRIM(o.hospital))),
                   o.latitude, o.longitude, o.nearest_international_airport_id, o.picurl, o.ratings,
                   EXISTS (SELECT 1 FROM jci_hospitals j WHERE LOWER(TRIM(j.hospital)) = LOWER(TRIM(o.hospital)))
            FROM malaysia_output o
            {where}
            ORDER BY o.hospital
            LIMIT %s OFFSET %s
            """,
            params + [PER_PAGE, (page - 1) * PER_PAGE],
        )
        rows = [{
            "name": r[0], "city": r[1] or "", "has_coords": r[2] is not None and r[3] is not None,
            "airport": r[4] or "", "has_pic": bool(r[5]), "rating": r[6], "is_jci": r[7],
        } for r in cur.fetchall()]
    finally:
        cur.close()
        conn.close()

    return render_template(
        "admin/hospitals.html", rows=rows, total=total, page=page, pages=pages,
        q=q, filter_key=filter_key, filters={k: v[1] for k, v in FILTERS.items()},
    )


# ---------------------------------------------------------------------------
# Edit one hospital
# ---------------------------------------------------------------------------
FIELDS = ["address", "telp", "ratings", "review", "closeday", "openhour", "url", "picurl",
          "latitude", "longitude", "nearest_airport_id", "nearest_domestic_airport_id",
          "nearest_international_airport_id"]


def parse_float(text, low, high, label, errors):
    text = text.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        errors.append(f"{label} must be a number.")
        return None
    if not low <= value <= high:
        errors.append(f"{label} must be between {low} and {high}.")
        return None
    return value


def parse_url(text, label, errors):
    text = text.strip()
    if not text:
        return None
    if not text.startswith(("http://", "https://")) or " " in text:
        errors.append(f"{label} must start with http:// or https:// and contain no spaces.")
        return None
    return text


def validate_form(form, cur):
    """Returns (values, errors, warnings). Values are ready for the UPDATE."""
    errors, warnings = [], []
    v = {}

    v["address"] = form.get("address", "").strip()[:500] or None
    v["closeday"] = form.get("closeday", "").strip()[:200] or None
    v["openhour"] = form.get("openhour", "").strip()[:200] or None

    digits = "".join(ch for ch in form.get("telp", "") if ch.isdigit())
    if len(digits) > 15:
        errors.append("Telephone can have at most 15 digits.")
    v["telp"] = int(digits) if digits and len(digits) <= 15 else None

    v["ratings"] = parse_float(form.get("ratings", ""), 0, 5, "Rating", errors)

    reviews = form.get("review", "").strip()
    if reviews and not reviews.isdigit():
        errors.append("Review count must be a whole number.")
        v["review"] = None
    else:
        v["review"] = int(reviews) if reviews else None

    v["url"] = parse_url(form.get("url", ""), "Website", errors)
    v["picurl"] = parse_url(form.get("picurl", ""), "Picture URL", errors)

    lat = parse_float(form.get("latitude", ""), -90, 90, "Latitude", errors)
    lon = parse_float(form.get("longitude", ""), -180, 180, "Longitude", errors)
    if (lat is None) != (lon is None) and not any("itude" in e for e in errors):
        errors.append("Enter both latitude and longitude, or leave both empty.")
    v["latitude"], v["longitude"] = lat, lon
    if lat is not None and lon is not None and not (0.5 <= lat <= 7.8 and 99.0 <= lon <= 119.5):
        warnings.append("These coordinates are outside Malaysia. Latitude and longitude may be swapped.")

    for field, label in (("nearest_airport_id", "Nearest airport"),
                         ("nearest_domestic_airport_id", "Nearest domestic airport"),
                         ("nearest_international_airport_id", "Nearest international airport")):
        code = form.get(field, "").strip().upper()
        if not code:
            v[field] = None
            continue
        cur.execute("SELECT 1 FROM airports WHERE id = %s", (code,))
        if not cur.fetchone():
            errors.append(f"{label}: '{code}' is not in the airports table.")
        v[field] = code

    return v, errors, warnings


def load_hospital(cur, name):
    cur.execute(
        f"""
        SELECT o.hospital, o.w_score,
               (SELECT MIN(h.city) FROM hospitals h WHERE LOWER(TRIM(h.hospital)) = LOWER(TRIM(o.hospital))),
               (SELECT STRING_AGG(DISTINCT h.major, ', ') FROM hospitals h WHERE LOWER(TRIM(h.hospital)) = LOWER(TRIM(o.hospital))),
               (SELECT STRING_AGG(DISTINCT j.certification, ', ') FROM jci_hospitals j WHERE LOWER(TRIM(j.hospital)) = LOWER(TRIM(o.hospital))),
               {", ".join("o." + f for f in FIELDS)}
        FROM malaysia_output o
        WHERE o.hospital = %s
        """,
        (name,),
    )
    row = cur.fetchone()
    if not row:
        return None
    info = {"name": row[0], "w_score": row[1], "city": row[2] or "", "majors": row[3] or "",
            "certification": row[4] or ""}
    values = dict(zip(FIELDS, row[5:]))
    return info, values


def to_form_strings(values):
    """DB values -> strings for the form inputs."""
    out = {}
    for key, val in values.items():
        if val is None:
            out[key] = ""
        elif key == "telp":
            out[key] = str(int(val))
        else:
            out[key] = str(val)
    return out


@admin_bp.route("/hospital", methods=["GET", "POST"])
@login_required
def hospital_edit():
    name = request.values.get("name", "")
    back = safe_next(request.values.get("back"), url_for("admin.hospitals"))

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        loaded = load_hospital(cur, name)
        if not loaded:
            flash("Hospital not found.", "error")
            return redirect(url_for("admin.hospitals"))
        info, db_values = loaded
        form_values = to_form_strings(db_values)
        errors, warnings = [], []

        if request.method == "POST":
            form_values = {f: request.form.get(f, "") for f in FIELDS}
            values, errors, warnings = validate_form(request.form, cur)
            if not errors:
                sets = ", ".join(f"{f} = %s" for f in FIELDS)
                cur.execute(f"UPDATE malaysia_output SET {sets} WHERE hospital = %s",
                            [values[f] for f in FIELDS] + [name])
                conn.commit()
                flash(f"Saved “{name}”.", "success")
                for w in warnings:
                    flash(w, "warning")
                return redirect(back)
    finally:
        cur.close()
        conn.close()

    return render_template("admin/hospital_edit.html", info=info, v=form_values,
                           errors=errors, warnings=warnings, back=back)


# ---------------------------------------------------------------------------
# Helpers for the edit form (called by static/js/admin.js)
# ---------------------------------------------------------------------------
@admin_bp.route("/api/geocode")
@login_required
def api_geocode():
    """Look an address up on OpenStreetMap (Nominatim)."""
    query = request.args.get("q", "").strip()
    if len(query) < 5:
        return jsonify({"error": "Address is too short to look up."}), 400
    try:
        res = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "limit": 1, "countrycodes": "my,sg"},
            headers={"User-Agent": "MedicalTourismProject/1.0 (admin tool)"},
            timeout=10,
        )
        data = res.json()
    except (requests.RequestException, ValueError):
        return jsonify({"error": "The address lookup service is not available right now."}), 502

    if not data:
        return jsonify({"error": "No match found. Try a shorter address (street, city, postcode)."}), 404
    return jsonify({"lat": float(data[0]["lat"]), "lon": float(data[0]["lon"]),
                    "label": data[0].get("display_name", "")})


@admin_bp.route("/api/nearest-airports")
@login_required
def api_nearest_airports():
    """Nearest airport overall, nearest domestic and nearest international to a point."""
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        return jsonify({"error": "Enter valid coordinates first."}), 400

    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT id, name, category, latitude, longitude FROM airports "
                    "WHERE latitude IS NOT NULL AND longitude IS NOT NULL")
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()

    ranked = sorted(rows, key=lambda r: haversine_km(lat, lon, float(r[3]), float(r[4])))

    def pack(row):
        if not row:
            return None
        return {"id": row[0], "name": row[1],
                "km": round(haversine_km(lat, lon, float(row[3]), float(row[4])), 1)}

    return jsonify({
        "nearest": pack(ranked[0] if ranked else None),
        "domestic": pack(next((r for r in ranked if r[2] == "domestic"), None)),
        "international": pack(next((r for r in ranked if r[2] == "international"), None)),
    })

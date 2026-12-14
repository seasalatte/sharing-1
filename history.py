"""User history for logged-in visitors.

Saved (only for the logged-in user, never shared):
  * hospitals viewed   - one row per hospital, with a view count and the last time
  * searches           - the text and filters used (page 1 only)
  * flight searches    - airports, dates and passengers only (never the prices)

Everything is capped, can be cleared from the History page, and is deleted together
with the account (ON DELETE CASCADE).
"""
from datetime import datetime, timezone

from flask import Blueprint, flash, redirect, render_template, request, url_for

from auth import current_user, login_required
from common import get_db_connection, to_float
from hospitals import fetch_all_hospitals, fetch_hospitals_by_names

history_bp = Blueprint("history", __name__)

MAX_VIEWS = 50      # distinct hospitals kept per user
MAX_SEARCHES = 20
MAX_FLIGHTS = 20

TABLES = {
    "views": "user_hospital_views",
    "searches": "user_searches",
    "flights": "user_flight_searches",
}


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def ensure_history_tables():
    """Created at startup (after the users table)."""
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_hospital_views (
                user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                hospital     TEXT NOT NULL,
                view_count   INTEGER NOT NULL DEFAULT 1,
                first_viewed TIMESTAMPTZ NOT NULL DEFAULT now(),
                last_viewed  TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (user_id, hospital)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_searches (
                id         SERIAL PRIMARY KEY,
                user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                q          TEXT NOT NULL DEFAULT '',
                city       TEXT NOT NULL DEFAULT '',
                specialty  TEXT NOT NULL DEFAULT '',
                jci_only   BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS user_searches_user_idx ON user_searches (user_id, created_at DESC)")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_flight_searches (
                id          SERIAL PRIMARY KEY,
                user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                hospital    TEXT NOT NULL DEFAULT '',
                origin      CHAR(3) NOT NULL,
                destination CHAR(3) NOT NULL,
                depart_date DATE NOT NULL,
                return_date DATE,
                adults      SMALLINT NOT NULL DEFAULT 1,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS user_flights_user_idx ON user_flight_searches (user_id, created_at DESC)")
        conn.commit()
    finally:
        cur.close()
        conn.close()


def _db(work, default=None):
    """Run work(cur) on its own connection. History must never break a page, so errors are
    printed and the default is returned."""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            result = work(cur)
            conn.commit()
            return result
        finally:
            cur.close()
            conn.close()
    except Exception as err:  # noqa: BLE001
        print("History error:", err)
        return default


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------
def record_view(user_id, hospital):
    """A view counts once per 30 minutes; the 'last viewed' time is always refreshed."""
    def work(cur):
        cur.execute(
            """
            INSERT INTO user_hospital_views (user_id, hospital) VALUES (%s, %s)
            ON CONFLICT (user_id, hospital) DO UPDATE SET
                view_count = user_hospital_views.view_count
                    + CASE WHEN now() - user_hospital_views.last_viewed > interval '30 minutes' THEN 1 ELSE 0 END,
                last_viewed = now()
            """, (user_id, hospital))
        cur.execute(
            """
            DELETE FROM user_hospital_views
            WHERE user_id = %s AND hospital NOT IN (
                SELECT hospital FROM user_hospital_views WHERE user_id = %s
                ORDER BY last_viewed DESC LIMIT %s)
            """, (user_id, user_id, MAX_VIEWS))
    _db(work)


def record_search(user_id, q, city, specialty, jci_only):
    """Page-1 searches that actually used the text box or a filter."""
    q, city, specialty = (q or "").strip()[:100], (city or "").strip(), (specialty or "").strip()
    if not (q or city or specialty or jci_only):
        return

    def work(cur):
        cur.execute(
            "SELECT id, q, city, specialty, jci_only FROM user_searches WHERE user_id = %s "
            "ORDER BY created_at DESC, id DESC LIMIT 1", (user_id,))
        last = cur.fetchone()
        if last and (last[1].lower(), last[2], last[3], last[4]) == (q.lower(), city, specialty, bool(jci_only)):
            cur.execute("UPDATE user_searches SET created_at = now() WHERE id = %s", (last[0],))
        else:
            cur.execute("INSERT INTO user_searches (user_id, q, city, specialty, jci_only) VALUES (%s,%s,%s,%s,%s)",
                        (user_id, q, city, specialty, bool(jci_only)))
        cur.execute(
            "DELETE FROM user_searches WHERE user_id = %s AND id NOT IN ("
            "SELECT id FROM user_searches WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT %s)",
            (user_id, user_id, MAX_SEARCHES))
    _db(work)


def record_flight_search(user_id, hospital, origin, destination, depart, ret, adults):
    """Airports, dates and passengers only. The prices are never stored."""
    def work(cur):
        cur.execute(
            "SELECT id, hospital, origin, destination, depart_date::text, COALESCE(return_date::text, ''), adults "
            "FROM user_flight_searches WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT 1", (user_id,))
        last = cur.fetchone()
        same = (hospital, origin, destination, depart, ret or "", adults)
        if last and tuple(last[1:]) == same:
            cur.execute("UPDATE user_flight_searches SET created_at = now() WHERE id = %s", (last[0],))
        else:
            cur.execute(
                "INSERT INTO user_flight_searches (user_id, hospital, origin, destination, depart_date, return_date, adults) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (user_id, hospital, origin, destination, depart, ret or None, adults))
        cur.execute(
            "DELETE FROM user_flight_searches WHERE user_id = %s AND id NOT IN ("
            "SELECT id FROM user_flight_searches WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT %s)",
            (user_id, user_id, MAX_FLIGHTS))
    _db(work)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def get_recent_views(user_id, limit=MAX_VIEWS):
    def work(cur):
        cur.execute("SELECT hospital, view_count, last_viewed FROM user_hospital_views "
                    "WHERE user_id = %s ORDER BY last_viewed DESC LIMIT %s", (user_id, limit))
        return [{"name": r[0], "view_count": r[1], "last_viewed": r[2]} for r in cur.fetchall()]
    return _db(work, [])


def get_recent_searches(user_id, limit=MAX_SEARCHES):
    def work(cur):
        cur.execute("SELECT q, city, specialty, jci_only, created_at FROM user_searches "
                    "WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT %s", (user_id, limit))
        return [{"q": r[0], "city": r[1], "specialty": r[2], "jci_only": r[3], "created_at": r[4]}
                for r in cur.fetchall()]
    return _db(work, [])


def get_recent_flights(user_id, limit=MAX_FLIGHTS):
    def work(cur):
        cur.execute("SELECT hospital, origin, destination, depart_date::text, COALESCE(return_date::text, ''), "
                    "adults, created_at FROM user_flight_searches "
                    "WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT %s", (user_id, limit))
        return [{"hospital": r[0], "origin": r[1], "destination": r[2], "depart": r[3], "ret": r[4],
                 "adults": r[5], "created_at": r[6]} for r in cur.fetchall()]
    return _db(work, [])


def get_counts(user_id):
    def work(cur):
        counts = {}
        for key, table in TABLES.items():
            cur.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = %s", (user_id,))   # fixed table names
            counts[key] = cur.fetchone()[0]
        return counts
    return _db(work, {"views": 0, "searches": 0, "flights": 0})


def clear_history(user_id, kind):
    keys = list(TABLES) if kind == "all" else [kind]
    def work(cur):
        for key in keys:
            cur.execute(f"DELETE FROM {TABLES[key]} WHERE user_id = %s", (user_id,))      # fixed table names
    _db(work)


def search_label(s):
    """'cardio · Selangor · JCI only' for a saved search."""
    parts = [f"“{s['q']}”"] if s["q"] else []
    if s["city"]:
        parts.append(s["city"].title())
    if s["specialty"]:
        parts.append(s["specialty"].title())
    if s["jci_only"]:
        parts.append("JCI only")
    return " · ".join(parts) or "All hospitals"


def time_ago(dt):
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    seconds = int((datetime.now(timezone.utc) - dt).total_seconds())
    if seconds < 60:
        return "just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} h ago"
    days = hours // 24
    if days < 30:
        return f"{days} day{'s' if days != 1 else ''} ago"
    return dt.strftime("%b %d, %Y")


# ---------------------------------------------------------------------------
# "For you" recommendations (a plain, explainable score: no machine learning)
# ---------------------------------------------------------------------------
def _majors(hospital):
    return [m.strip() for m in (hospital.get("majors") or "").split(",") if m.strip()]


def recommend_for_user(user_id, limit=10):
    """Hospitals similar to the ones the user viewed recently, never including those already viewed.
    Returns [] when there is no history yet."""
    views = get_recent_views(user_id, 20)
    if not views:
        return []

    def work(cur):
        return fetch_all_hospitals(cur)
    everyone = _db(work, [])
    if not everyone:
        return []
    by_name = {h["name"]: h for h in everyone}

    # What the user seems to like: recent views weigh more, repeat views a little more (max 3)
    city_w, major_w, jci_w, total = {}, {}, 0.0, 0.0
    viewed_hospitals = []
    for rank, v in enumerate(views):
        h = by_name.get(v["name"])
        if not h:
            continue
        viewed_hospitals.append(h)
        w = (1 / (1 + 0.2 * rank)) * min(v["view_count"], 3)
        total += w
        city_w[h["city"]] = city_w.get(h["city"], 0) + w
        for m in _majors(h):
            major_w[m] = major_w.get(m, 0) + w
        if h["is_jci"]:
            jci_w += w
    if total == 0:
        return []

    viewed = {v["name"] for v in views}
    best = max((to_float(h["w_score"]) for h in everyone), default=0) or 1.0

    scored = []
    for h in everyone:
        if h["name"] in viewed:
            continue
        majors = _majors(h)
        major_match = min(1.0, sum(major_w.get(m, 0) for m in majors) / total)
        city_match = city_w.get(h["city"], 0) / total
        jci_bonus = (jci_w / total) if h["is_jci"] else 0.0
        base = to_float(h["w_score"]) / best
        score = 0.4 * major_match + 0.3 * city_match + 0.1 * jci_bonus + 0.2 * base

        # Explain it with the most recently viewed hospital that shares something
        reason = None
        for seen in viewed_hospitals:
            shared = [m for m in majors if m in _majors(seen)]
            if shared:
                reason = f"Because you viewed {seen['name']} ({shared[0]})"
                break
        if reason is None:
            for seen in viewed_hospitals:
                if seen["city"] == h["city"]:
                    reason = f"Because you viewed {seen['name']} in {h['city']}"
                    break
        scored.append((score, h, reason))

    scored.sort(key=lambda t: (-t[0], t[1]["name"]))
    result = []
    for _, h, reason in scored[:limit]:
        item = dict(h)
        item["note"] = reason
        result.append(item)
    return result


# ---------------------------------------------------------------------------
# History page
# ---------------------------------------------------------------------------
@history_bp.route("/history")
@login_required
def history_page():
    user = current_user()
    tab = request.args.get("tab", "views")
    if tab not in TABLES:
        tab = "views"

    counts = get_counts(user["id"])
    hospitals, searches, flights = [], [], []

    if tab == "views":
        rows = get_recent_views(user["id"], MAX_VIEWS)
        by_name = _db(lambda cur: fetch_hospitals_by_names(cur, [r["name"] for r in rows]), {})
        for r in rows:
            h = by_name.get(r["name"])
            if h:
                h = dict(h)
                times = f"{r['view_count']} time{'s' if r['view_count'] != 1 else ''}"
                h["note"] = f"Viewed {times} · last {time_ago(r['last_viewed'])}"
                hospitals.append(h)

    elif tab == "searches":
        for s in get_recent_searches(user["id"]):
            searches.append({
                "label": search_label(s),
                "when": time_ago(s["created_at"]),
                "url": url_for("search_hospitals", q=s["q"] or None, city=s["city"] or None,
                               category_2=s["specialty"] or None, jci_only="on" if s["jci_only"] else None),
            })

    else:
        for f in get_recent_flights(user["id"]):
            f = dict(f)
            f["when"] = time_ago(f["created_at"])
            f["url"] = (url_for("hospital_detail_route", hospital_name=f["hospital"],
                                depart_date=f["depart"], return_date=f["ret"] or None)
                        if f["hospital"] else None)
            flights.append(f)

    return render_template("history.html", tab=tab, counts=counts, hospitals=hospitals,
                           searches=searches, flights=flights)


@history_bp.route("/history/clear", methods=["POST"])
@login_required
def history_clear():
    kind = request.form.get("kind", "")
    if kind not in (*TABLES, "all"):
        return redirect(url_for("history.history_page"))
    clear_history(current_user()["id"], kind)
    flash("History cleared." if kind != "all" else "All your history was cleared.", "success")
    return redirect(url_for("history.history_page", tab="views" if kind == "all" else kind))

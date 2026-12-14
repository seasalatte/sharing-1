"""Helpers shared by app.py (public site) and admin.py (後台)."""
import math
import os

import psycopg2


def get_db_connection():
    return psycopg2.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=os.environ.get("DB_PORT", "5432"),
        database=os.environ.get("DB_NAME", "mock"),
        user=os.environ.get("DB_USER", "postgres"),
        password=os.environ["DB_PASSWORD"],
        sslmode=os.environ.get("DB_SSLMODE", "prefer"),   # use "require" on a hosted database
        connect_timeout=int(os.environ.get("DB_CONNECT_TIMEOUT", "10")),   # seconds; fail fast, don't hang
    )


def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance between two lat/lon points, in km."""
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# Small security helpers shared by the whole site
# ---------------------------------------------------------------------------
import hmac
import secrets
import time
from collections import defaultdict, deque

from flask import session


class RateLimiter:
    """Allow `limit` events per `window` seconds for each key (kept in memory)."""

    def __init__(self, limit, window):
        self.limit = limit
        self.window = window
        self._events = defaultdict(deque)

    def _trim(self, key):
        events = self._events[key]
        now = time.time()
        while events and now - events[0] > self.window:
            events.popleft()
        return events

    def blocked(self, key):
        return len(self._trim(key)) >= self.limit

    def record(self, key):
        self._trim(key).append(time.time())

    def hit(self, key):
        """Record an event. Returns False when the key is over its limit."""
        if self.blocked(key):
            return False
        self.record(key)
        return True


def csrf_token():
    """One token per browser session; every POST form / fetch must send it back."""
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def csrf_valid(sent):
    expected = session.get("csrf", "")
    return bool(expected) and hmac.compare_digest(str(sent).encode(), expected.encode())


def safe_redirect_target(target, default="/"):
    """Only allow redirects to a path on this site (stops open-redirect tricks)."""
    if (target and target.startswith("/") and not target.startswith("//")
            and "\\" not in target and "\n" not in target and "\r" not in target):
        return target
    return default


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------
def to_float(value, default=0.0):
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def to_int(value, default=0):
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default

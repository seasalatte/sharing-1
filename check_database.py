"""Tests the database connection the same way the website makes it.

Run it from your project folder (the one with app.py):

    python check_database.py

It reads your .env, tries to connect, and tells you what is wrong in plain words.
It never prints your password.
"""
import os
import sys

from dotenv import load_dotenv

load_dotenv()

from common import get_db_connection  # noqa: E402  (after load_dotenv so .env is read)

NEEDED = ["airports", "malaysia_output", "hospitals", "jci_hospitals"]
CREATED_BY_SITE = ["users", "user_hospital_views", "user_searches", "user_flight_searches"]


def explain(error_text, host):
    """Turn a database error into advice."""
    t = error_text.lower()
    if "tenant or user not found" in t:
        return ("The username is wrong for the pooler. With the Supabase pooler it must look like "
                "postgres.YOUR-PROJECT-REF (with the dot and the project reference), "
                "exactly as shown on Supabase's Connect screen.")
    if "password authentication failed" in t:
        return ("The password (or username) was rejected. Check DB_PASSWORD. If you forgot the "
                "Supabase database password, reset it in Supabase: Project Settings > Database.")
    if "could not translate host name" in t or "name or service not known" in t:
        return f"The host '{host}' was not found. Check DB_HOST for typos and that you are online."
    if "network is unreachable" in t or "cannot assign requested address" in t:
        return ("Your network cannot reach this address. Supabase's direct address (db.xxxx.supabase.co) "
                "is IPv6-only on the free plan. Use the 'Session pooler' details from Supabase's "
                "Connect screen instead (host like aws-0-....pooler.supabase.com, port 5432).")
    if "timeout" in t or "timed out" in t:
        return ("The connection timed out. Either the project is paused (open it in the Supabase "
                "dashboard to wake it up and try again), the host/port is wrong, or a firewall blocks it.")
    if "connection refused" in t:
        return "Nothing is listening at that host and port. Check DB_HOST and DB_PORT (Supabase pooler: 5432)."
    if "does not exist" in t and "database" in t:
        return "That database name does not exist. On Supabase it is normally 'postgres' (set DB_NAME=postgres)."
    if "ssl" in t:
        return "There is an SSL problem. For Supabase set DB_SSLMODE=require in your .env."
    return "I don't know this one. Please send me the line below."


def main():
    host = os.environ.get("DB_HOST", "localhost")
    print(f"Connecting to {host}:{os.environ.get('DB_PORT', '5432')}  "
          f"database={os.environ.get('DB_NAME', 'mock')}  user={os.environ.get('DB_USER', 'postgres')}  "
          f"sslmode={os.environ.get('DB_SSLMODE', 'prefer')}")

    if "DB_PASSWORD" not in os.environ:
        print("\nPROBLEM  DB_PASSWORD is missing from your .env file.")
        return 1

    try:
        conn = get_db_connection()
    except Exception as err:  # noqa: BLE001
        message = str(err).strip().splitlines()[0] if str(err).strip() else repr(err)
        print("\nPROBLEM  Could not connect.")
        print("  What it means:", explain(str(err), host))
        print("  Raw error    :", message)
        return 1

    cur = conn.cursor()
    try:
        cur.execute("SHOW server_version")
        print("\nOK       Connected. PostgreSQL version", cur.fetchone()[0])
        try:
            cur.execute("SELECT COALESCE(ssl, false) FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
            row = cur.fetchone()
            print("OK       Encrypted connection (SSL):", "yes" if row and row[0] else "no")
        except Exception:  # noqa: BLE001
            conn.rollback()

        cur.execute("SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname = 'public'")
        tables = {name: rls for name, rls in cur.fetchall()}

        print("\nData tables (these must exist and have rows):")
        problems = 0
        for name in NEEDED:
            if name not in tables:
                print(f"   PROBLEM  {name:<22} missing. Load your data first (pg_dump / psql).")
                problems += 1
                continue
            cur.execute(f'SELECT COUNT(*) FROM "{name}"')
            count = cur.fetchone()[0]
            flag = "OK     " if count else "PROBLEM"
            problems += 0 if count else 1
            print(f"   {flag}  {name:<22} {count} rows")

        print("\nTables the website creates by itself on its first start:")
        for name in CREATED_BY_SITE:
            if name in tables:
                cur.execute(f'SELECT COUNT(*) FROM "{name}"')
                print(f"   exists   {name:<22} {cur.fetchone()[0]} rows")
            else:
                print(f"   not yet  {name:<22} (will be created when you start the site)")

        if "supabase" in host:
            off = [n for n, rls in tables.items() if not rls]
            print("\nRow Level Security (keeps Supabase's public API from reading your tables):")
            if off:
                print("   PROBLEM  OFF for:", ", ".join(sorted(off)))
                print("            Run the 'ENABLE ROW LEVEL SECURITY' command in Supabase's SQL editor.")
            else:
                print("   OK       ON for every table")
        return 1 if problems else 0
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

"""Checks your admin login settings the same way the website reads them.

Run it from your project folder (the one with app.py):

    python check_admin_login.py

It never prints your password or the hash. Remember: the admin panel has its OWN login page,
/admin/login (not /login), and Flask must be restarted after you edit .env.
"""
from getpass import getpass

from dotenv import dotenv_values, find_dotenv
from werkzeug.security import check_password_hash


def diagnose(env_path, username=None, password=None):
    """Returns a list of (ok, message) lines."""
    out = []
    if not env_path:
        return [(False, ".env was not found. Run this from the folder that contains app.py.")]
    out.append((True, f"Using the .env file at: {env_path}"))

    raw = open(env_path, "rb").read()
    if raw.startswith(b"\xef\xbb\xbf"):
        out.append((False, "The .env file starts with an invisible BOM character (saved by Notepad). "
                           "Save it again as plain UTF-8 without BOM."))

    lines = raw.decode("utf-8", errors="replace").splitlines()
    hash_lines = [ln for ln in lines if ln.strip().startswith("ADMIN_PASSWORD_HASH")]
    if len(hash_lines) > 1:
        out.append((False, f"ADMIN_PASSWORD_HASH appears {len(hash_lines)} times. Only the LAST one is used, "
                           "so delete the extra (empty) lines and keep one."))

    values = dotenv_values(env_path)
    expected_user = values.get("ADMIN_USERNAME") or "admin"
    hashed = values.get("ADMIN_PASSWORD_HASH") or ""

    if not hashed:
        out.append((False, "ADMIN_PASSWORD_HASH is missing or empty, so the admin login is switched off "
                           "(the page says 'not set up yet'). Run make_admin_password.py and paste its line."))
        return out

    if any(ch.isspace() for ch in hashed):
        out.append((False, "ADMIN_PASSWORD_HASH contains a line break or a space inside it (a long line got "
                           "wrapped when it was copied). The whole hash must be on ONE line. "
                           "Run make_admin_password.py again and paste it carefully."))
        return out

    if not hashed.startswith(("scrypt:", "pbkdf2:")) or hashed.count("$") != 2:
        out.append((False, "ADMIN_PASSWORD_HASH looks cut off or edited. The whole hash must be on ONE line "
                           "(turn off word-wrap in your editor), with nothing added inside it. "
                           "Run make_admin_password.py again."))
        return out
    out.append((True, "ADMIN_PASSWORD_HASH is present and has the right shape."))
    out.append((True, f"The admin username the website expects is: {expected_user}"))

    if username is not None:
        if username != expected_user:
            out.append((False, f"The username you typed does not match '{expected_user}' (it is case-sensitive)."))
        else:
            try:
                good = check_password_hash(hashed, password or "")
            except ValueError:
                good = False
            out.append((good, "This username and password are correct." if good else
                        "The password does not match this hash. Run make_admin_password.py again and "
                        "paste the new line (and make sure you type the same password)."))
    return out


def main():
    env_path = find_dotenv(usecwd=True)
    results = diagnose(env_path)
    # Only ask for the password when the settings look usable
    if results and all(ok for ok, _ in results):
        expected = next((m.split(": ", 1)[1] for ok, m in results if m.startswith("The admin username")), "admin")
        user = input(f"Admin username [{expected}]: ").strip() or expected
        results = diagnose(env_path, user, getpass("Admin password (typing is hidden): "))

    print()
    for ok, message in results:
        print(("OK     " if ok else "PROBLEM"), message)
    print("\nLogin page for the admin panel: http://127.0.0.1:5000/admin/login")
    print("(the normal /login page is for visitors and will NOT accept the admin account)")
    print("After editing .env, stop Flask (Ctrl+C) and start it again.")


if __name__ == "__main__":
    main()

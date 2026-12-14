"""Run this once to create the admin password hash:

    python make_admin_password.py

Then paste the printed line into your .env file (together with ADMIN_USERNAME).
The password itself is never stored anywhere.
"""
import sys
from getpass import getpass

from werkzeug.security import generate_password_hash

password = getpass("New admin password (at least 10 characters): ")
if len(password) < 10:
    sys.exit("Too short. Please use at least 10 characters.")
if password != getpass("Repeat the password: "):
    sys.exit("The two passwords do not match.")

print()
print("Add these two lines to your .env file:")
print()
print("ADMIN_USERNAME=admin")
print("ADMIN_PASSWORD_HASH='" + generate_password_hash(password) + "'")

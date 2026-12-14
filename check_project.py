"""Run from your project folder:   python check_project.py
Lists any file the website needs that is missing or in the wrong place."""
import os

NEEDED = """
app.py auth.py admin.py common.py countries.py flights.py hospitals.py history.py requirements.txt
templates/base.html templates/index.html templates/search.html templates/hospital_detail.html
templates/login.html templates/register.html templates/error.html templates/history.html
templates/partials/_icons.html templates/partials/_hospital_list.html
static/css/style.css static/js/site.js static/js/globe.js static/js/home.js static/js/register.js
static/js/hospital_map.js static/js/flights.js static/vendor/d3.min.js
static/data/land.json static/data/countries.json static/images/picplaceholder.jpg
""".split()

ADMIN_ONLY = """
templates/admin/admin_base.html templates/admin/login.html templates/admin/dashboard.html
templates/admin/hospitals.html templates/admin/hospital_edit.html
static/css/admin.css static/js/admin.js make_admin_password.py
""".split()

OLD_OR_MISPLACED = ["templates/hospital_list.html", "templates/icons.html", "templates/_icons.html",
                    "templates/_hospital_list.html"]

missing = [p for p in NEEDED if not os.path.isfile(p)]
missing_admin = [p for p in ADMIN_ONLY if not os.path.isfile(p)]
misplaced = [p for p in OLD_OR_MISPLACED if os.path.isfile(p)]

print("Website files:", "all present" if not missing else f"{len(missing)} MISSING")
for p in missing:
    print("   missing:", p)
print("Admin panel files:", "all present" if not missing_admin else f"{len(missing_admin)} missing (only needed for /admin)")
for p in missing_admin:
    print("   missing:", p)
for p in misplaced:
    print("Old or misplaced file, please delete it:", p)
if not os.path.isfile(".env"):
    print("Note: there is no .env file here (it holds your passwords and keys).")

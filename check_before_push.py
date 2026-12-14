"""Checks your project BEFORE you push it to GitHub.

Run it from your project folder (the one with app.py):

    python check_before_push.py

It looks for the mistakes that matter: secrets in your files, a .gitignore that is missing
something (or hides something the site needs), and a .env that Git already knows about.
It never prints a full password or key, only the first few characters.
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path.cwd()
SKIP_DIRS = {".git", "env", "venv", ".venv", "node_modules", "__pycache__", ".idea", ".vscode"}
SKIP_SUFFIXES = (".min.js", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".zip", ".pyc",
                 ".woff", ".woff2", ".ttf", ".pdf", ".dump")
SKIP_PARTS = ("static/vendor/", "static/data/")
MAX_SCAN_BYTES = 1_000_000
BIG_FILE_BYTES = 5_000_000

# Files the deployed site needs: if Git would not include them, the site breaks online.
MUST_BE_COMMITTED = [
    "app.py", "requirements.txt", "static/css/style.css", "static/data/land.json",
    "static/data/countries.json", "static/vendor/d3.min.js", "static/images/picplaceholder.jpg",
    "templates/base.html", "templates/partials/_icons.html", "templates/partials/_hospital_list.html",
]

PATTERNS = [
    ("a password written in the code",
     re.compile(r"""(?i)[A-Za-z_]*pass(?:word|wd)?\s*[:=]\s*(['"])([^'"\n]{4,})\1""")),
    ("an API key or secret written in the code",
     re.compile(r"""(?i)\b[A-Za-z_]*(?:api[_-]?key|secret|token)\b\s*[:=]\s*(['"])([A-Za-z0-9_\-.=+/]{16,})\1""")),
    ("a long key (looks like an API key or JWT)", re.compile(r"eyJ[A-Za-z0-9+/=_-]{30,}")),
    ("a database address that contains a password", re.compile(r"postgres(?:ql)?://[^:\s/]+:[^@\s]+@")),
    ("a private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]
PLACEHOLDER = re.compile(r"(?i)(your[-_ ]|change[-_]?me|example|placeholder|xxx|<.*>|\*{3,}|not-a-real|dummy)")

results = []   # (level, message)   level: OK / WARN / STOP


def add(level, message):
    results.append((level, message))


def run_git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def mask(text):
    text = text.strip()
    return text[:4] + "…" if len(text) > 6 else "…"


def listed_files(is_repo):
    """The files Git would commit (if this is a repo) or, before git init, every file that is not obviously junk."""
    if is_repo:
        out = run_git("ls-files", "--cached", "--others", "--exclude-standard", "-z").stdout
        return [p for p in out.split("\0") if p and (ROOT / p).is_file()]
    # Before 'git init' the .gitignore cannot be applied. Local secret files are meant to exist on your
    # laptop, so they are left out of this list; check_gitignore() already makes sure they are ignored.
    files = []
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT)
        if not path.is_file() or (set(rel.parts) & SKIP_DIRS):
            continue
        if rel.name == ".env" or (rel.name.startswith(".env.") and rel.name != ".env.example"):
            continue
        if rel.as_posix() == "data/users.json" or rel.parts[0] == "draft":
            continue
        files.append(rel.as_posix())
    return files


def check_gitignore():
    gi = ROOT / ".gitignore"
    if not gi.is_file():
        add("STOP", "There is no .gitignore file. Create one before your first 'git add' (see the guide).")
        return
    lines = [ln.strip() for ln in gi.read_text(encoding="utf-8", errors="replace").splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    has = lambda *names: any(ln.rstrip("/") in names for ln in lines)

    if has(".env", "/.env") or any(ln in (".env*", ".env.*") for ln in lines):
        add("OK", ".gitignore keeps .env out of Git.")
    else:
        add("STOP", ".gitignore does NOT list .env. Your passwords and keys would be uploaded.")

    venvs = [p.parent.name for p in ROOT.glob("*/pyvenv.cfg")]
    for name in venvs:
        if has(name, "/" + name):
            add("OK", f".gitignore keeps your virtual environment folder '{name}/' out of Git.")
        else:
            add("STOP", f"Your virtual environment folder '{name}/' is not in .gitignore (it holds thousands of files).")

    if has("__pycache__", "**/__pycache__") or "*.pyc" in lines:
        add("OK", ".gitignore skips __pycache__.")
    else:
        add("WARN", "Add __pycache__/ to .gitignore.")

    if (ROOT / "data" / "users.json").exists():
        if any("users.json" in ln for ln in lines) or has("data", "/data"):
            add("OK", ".gitignore keeps data/users.json (plain-text passwords) out of Git.")
        else:
            add("STOP", "data/users.json has plain-text passwords and is not in .gitignore.")

    if (ROOT / "static" / "data").is_dir():
        if has("data", "data/", "**/data", "static/data"):
            add("STOP", "A line in .gitignore hides the folder 'data', which also hides static/data/ "
                        "(the globe's map files). Use '/data/users.json' instead.")


def check_requirements():
    req = ROOT / "requirements.txt"
    if not req.is_file():
        add("STOP", "requirements.txt is missing. Render needs it to install your packages.")
        return
    text = req.read_text(encoding="utf-8", errors="replace").lower()
    for pkg, why in [("gunicorn", "the production web server"), ("flask", "the framework"),
                     ("psycopg2", "the database driver"), ("python-dotenv", "reads .env"),
                     ("requests", "flight and address lookups")]:
        if pkg not in text:
            add("STOP" if pkg == "gunicorn" else "WARN", f"requirements.txt does not list {pkg} ({why}).")
    if "gunicorn" in text:
        add("OK", "requirements.txt includes gunicorn.")


def check_git_state(is_repo):
    if not is_repo:
        add("WARN", "This folder is not a Git repository yet (no 'git init'). Run this checker again after "
                    "'git init' for the exact picture.")
        return
    if run_git("ls-files", "--error-unmatch", ".env").returncode == 0:
        add("STOP", ".env is TRACKED by Git right now. Run:  git rm --cached .env   then commit. "
                    "If it was ever pushed, change every password and key in it.")
    history = run_git("log", "--all", "--oneline", "--", ".env").stdout.strip()
    if history:
        add("STOP", ".env is in your Git HISTORY. Deleting it later does not remove it from the past commits. "
                    "Change every secret that was in it; for a clean start, delete the repository and re-create it.")
    if run_git("ls-files", "--error-unmatch", "data/users.json").returncode == 0:
        add("STOP", "data/users.json (plain-text passwords) is tracked by Git. Run: git rm --cached data/users.json")
    if not any(m == "STOP" for m, _ in results if "tracked" in _ or "HISTORY" in _):
        add("OK", "Git is not tracking .env, and .env is not in the history.")


def check_needed_files(is_repo, files):
    present = set(files)
    missing = [p for p in MUST_BE_COMMITTED if p not in present]
    if missing:
        for p in missing:
            exists = (ROOT / p).is_file()
            add("STOP", f"{p} " + ("exists but Git would IGNORE it (check .gitignore)." if exists
                                   else "is missing. The online site needs it."))
    else:
        add("OK", "All the files the online site needs would be included.")


def scan_secrets(files):
    findings = []
    for rel in files:
        low = rel.lower()
        if low.endswith(SKIP_SUFFIXES) or any(part in low for part in SKIP_PARTS):
            continue
        path = ROOT / rel
        try:
            size = path.stat().st_size
            if size > BIG_FILE_BYTES:
                add("WARN", f"{rel} is {size // 1_000_000} MB. Large files do not belong in the repository.")
            if size > MAX_SCAN_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if Path(rel).name == ".env":
            add("STOP", f"{rel} would be committed.")
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if len(line) > 2000:
                line = line[:2000]
            for label, pattern in PATTERNS:
                m = pattern.search(line)
                if not m:
                    continue
                secret = m.group(m.lastindex) if m.lastindex else m.group(0)
                if PLACEHOLDER.search(line) or "os.environ" in line or "request." in line or "form.get" in line:
                    continue
                findings.append((rel, lineno, label, mask(secret)))
    if findings:
        for rel, lineno, label, shown in findings:
            add("STOP", f"{rel}, line {lineno}: {label} ({shown}). Move it into .env, or keep this file out of Git.")
    else:
        add("OK", "No passwords or keys found written inside your files.")


def main():
    has_git = shutil.which("git") is not None
    is_repo = has_git and (ROOT / ".git").exists()
    if not (ROOT / "app.py").exists():
        print("Run this from your project folder (the one that contains app.py).")
        return 2
    if not has_git:
        add("WARN", "Git is not installed (or not in PATH). Install it from git-scm.com, then run this again.")

    check_gitignore()
    check_requirements()
    if has_git:
        check_git_state(is_repo)
    files = listed_files(is_repo)
    check_needed_files(is_repo, files)
    scan_secrets(files)

    print(f"Project folder: {ROOT}\n")
    for level in ("STOP", "WARN", "OK"):
        for lv, message in results:
            if lv == level:
                print(f"{lv:<5}  {message}")
    stops = sum(1 for lv, _ in results if lv == "STOP")
    print()
    if stops:
        print(f"{stops} problem(s) to fix BEFORE you push. Do not push yet.")
        return 1
    print("Nothing blocking found. It looks safe to push.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

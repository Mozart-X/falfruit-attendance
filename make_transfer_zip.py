"""Pack this project into a zip you can carry to another machine and push from.

    python make_transfer_zip.py

Writes ../attendance_trial_transfer.zip (next to the project, never inside it).

The whole point is the hidden .git folder: it carries the commits, the branch and
the history. A zip made by right-click -> "Send to -> Compressed folder" in
Explorer usually SKIPS hidden folders, which silently drops every commit and is
why this script exists.

Left out by default, because they are machine-local and would clobber whatever
the other machine already has:
    db.sqlite3      the live attendance data      (--with-db to include)
    media/          uploaded logos + staff photos (--with-media to include)
    .venv/ __pycache__/ staticfiles/ *.exe        (rebuildable, just bloat)

Both excluded files are already in .gitignore, so git never carried them anyway.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
OUT = PROJECT.parent / "attendance_trial_transfer.zip"

SKIP_DIRS = {
    "__pycache__", ".venv", "venv", ".ruff_cache", ".pytest_cache",
    "node_modules", "staticfiles", ".mypy_cache",
}
SKIP_SUFFIXES = {".pyc", ".pyo", ".exe", ".log"}
SKIP_NAMES = {"db.sqlite3", "db.sqlite3-journal", "db.sqlite3-wal", "db.sqlite3-shm",
              ".DS_Store", "Thumbs.db", OUT.name}


def git(*args: str) -> str:
    """Run a git command in the project, or return '' if git isn't usable here."""
    try:
        r = subprocess.run(["git", *args], cwd=PROJECT, capture_output=True,
                           text=True, check=True)
        return r.stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def should_skip(path: Path, *, with_db: bool, with_media: bool) -> bool:
    rel = path.relative_to(PROJECT)
    parts = rel.parts

    # .git must always go in — it IS the payload
    if parts and parts[0] == ".git":
        return False

    if any(p in SKIP_DIRS for p in parts):
        return True
    if path.name in SKIP_NAMES and not (with_db and path.name.startswith("db.sqlite3")):
        return True
    if path.suffix.lower() in SKIP_SUFFIXES:
        return True
    if parts and parts[0] == "media" and not with_media:
        return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--with-db", action="store_true",
                    help="include db.sqlite3 (OVERWRITES the other machine's data)")
    ap.add_argument("--with-media", action="store_true",
                    help="include media/ (uploaded logos and staff photos)")
    args = ap.parse_args()

    if not (PROJECT / ".git").exists():
        print("ERROR: no .git folder here. Nothing to transfer — a zip without it\n"
              "       carries no commits. Run this from the project root.", file=sys.stderr)
        return 1

    # warn about work that would not survive the trip
    dirty = git("status", "--porcelain")
    if dirty:
        n = len(dirty.splitlines())
        print(f"!! {n} uncommitted change(s). The FILES travel, but they arrive")
        print("   uncommitted, so commit them first if you want them in history:\n")
        for line in dirty.splitlines()[:10]:
            print(f"     {line}")
        print()

    branch = git("rev-parse", "--abbrev-ref", "HEAD") or "?"
    head = git("log", "--oneline", "-1") or "?"

    if OUT.exists():
        OUT.unlink()

    written = skipped = 0
    git_files = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(PROJECT.rglob("*")):
            if path.is_dir():
                continue
            if should_skip(path, with_db=args.with_db, with_media=args.with_media):
                skipped += 1
                continue
            rel = path.relative_to(PROJECT)
            try:
                z.write(path, Path(PROJECT.name) / rel)
            except (PermissionError, OSError) as e:
                print(f"   could not read {rel}: {e}", file=sys.stderr)
                skipped += 1
                continue
            written += 1
            if rel.parts and rel.parts[0] == ".git":
                git_files += 1

    # a zip with no git objects is the failure mode this script exists to prevent
    if git_files == 0:
        print("ERROR: nothing from .git made it in — the zip carries no commits.",
              file=sys.stderr)
        return 1

    with zipfile.ZipFile(OUT) as z:
        bad = z.testzip()
    if bad is not None:
        print(f"ERROR: zip is corrupt at {bad}", file=sys.stderr)
        return 1

    mb = OUT.stat().st_size / 1_048_576
    print(f"Wrote {OUT}")
    print(f"  {mb:.1f} MB · {written} files ({git_files} from .git) · {skipped} skipped")
    print(f"  branch {branch} · {head}")
    print(f"  db.sqlite3: {'INCLUDED' if args.with_db else 'excluded'}"
          f" · media/: {'INCLUDED' if args.with_media else 'excluded'}")
    print(f"""
On the other machine — extract somewhere NEW, do not unzip over the old folder:

    (extract the zip, then)
    cd {PROJECT.name}
    git log --oneline -3          # confirm the commits arrived
    git push -u origin {branch}

Then set the project up there:

    pip install -r requirements.txt
    python manage.py migrate
""")
    return 0


if __name__ == "__main__":
    sys.exit(main())

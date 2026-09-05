#!/bin/sh
# Nightly backup of everything that cannot be rebuilt from git.
#
#   db.sqlite3   every punch, every employee — the whole payroll record
#   media/       staff photos and branding uploads
#   .env         the secret key; without it old sessions and nothing else break,
#                but you want it to restore cleanly
#
# Install:
#   sudo ln -s /home/mozart/apps/attendance/deploy/backup.sh /etc/cron.daily/attendance-backup
#   sudo chmod +x /home/mozart/apps/attendance/deploy/backup.sh
# Run once by hand first, and check the output:
#   /home/mozart/apps/attendance/deploy/backup.sh
#
# No paths are hardcoded. The app directory is derived from where this script
# lives, so moving or renaming the checkout cannot silently break the backup —
# which is exactly what the old README snippet did: it pointed at /srv/attendance
# on a box where the app is somewhere else, so it would have backed up nothing
# and said nothing about it.
#
# Destination defaults to ~/backups/attendance for whoever runs it; override
# with ATTENDANCE_BACKUP_DIR. Keeps 30 days.
set -eu

# Resolve the symlink first. Installed the documented way this runs as
# /etc/cron.daily/attendance-backup, so $0 is the SYMLINK, and dirname/.. would
# make APP_DIR "/etc" — the script then looked for /etc/db.sqlite3 and died with
# a bare sqlite traceback. Running it by its real path masked this completely.
SELF="$(readlink -f "$0" 2>/dev/null || echo "$0")"
APP_DIR="$(cd "$(dirname "$SELF")/.." && pwd)"

if [ ! -f "$APP_DIR/db.sqlite3" ]; then
    echo "backup FAILED: no db.sqlite3 under $APP_DIR" >&2
    echo "  (script resolved to $SELF)" >&2
    exit 1
fi

# Destination follows whoever OWNS the app, not whoever runs the script. From
# /etc/cron.daily this runs as root, and defaulting to $HOME would quietly put
# every nightly backup in /root/backups — root-owned, and nowhere near the
# ~/backups the person who set it up had checked by hand.
OWNER="$(stat -c '%U' "$APP_DIR" 2>/dev/null || echo "")"
OWNER_HOME="$(getent passwd "$OWNER" 2>/dev/null | cut -d: -f6)"
DEST="${ATTENDANCE_BACKUP_DIR:-${OWNER_HOME:-$HOME}/backups/attendance}"
KEEP_DAYS="${ATTENDANCE_BACKUP_KEEP_DAYS:-30}"
STAMP="$(date +%F-%H%M)"
OUT="${DEST}/${STAMP}"

PY="${APP_DIR}/venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python)"

mkdir -p "$OUT"

# SQLite is in WAL mode (see settings.py), so recent commits live in
# db.sqlite3-wal and a plain `cp` of the main file can miss them, or catch a
# torn write if a punch lands mid-copy. sqlite3's own backup API takes a
# consistent snapshot of a live database instead.
"$PY" - "$APP_DIR/db.sqlite3" "$OUT/db.sqlite3" <<'EOF'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close(); src.close()
EOF

[ -d "$APP_DIR/media" ] && tar -czf "$OUT/media.tar.gz" -C "$APP_DIR" media
[ -f "$APP_DIR/.env" ] && cp "$APP_DIR/.env" "$OUT/env"

# Prove the copy is a readable database with rows in it, rather than trusting
# that a zero-byte file is a backup. A backup you have never restored is a
# rumour; this at least checks it opens.
ROWS="$("$PY" - "$OUT/db.sqlite3" <<'EOF'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
print(c.execute("select count(*) from clock_punch").fetchone()[0])
EOF
)"

find "$DEST" -maxdepth 1 -type d -name '20*' -mtime "+${KEEP_DAYS}" -exec rm -rf {} + 2>/dev/null || true

# Root's nightly run would otherwise leave backups the app owner cannot read,
# including the .env copy. Hand them back, and keep them off other accounts.
if [ -n "$OWNER" ] && [ "$(id -u)" = "0" ]; then
    chown -R "$OWNER" "$DEST" 2>/dev/null || true
fi
chmod -R go-rwx "$DEST" 2>/dev/null || true

echo "backup ok: $OUT  (${ROWS} punches, $(du -sh "$OUT" | cut -f1))"

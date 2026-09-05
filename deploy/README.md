# Deploying Fal Fruit Attendance on the VPS

Runs as its own service beside `falfruitnepal.com` on the same Ubuntu box.
Stack: **gunicorn** (app) → **nginx** (static + branding + proxy) → **named Cloudflare
tunnel** (permanent HTTPS hostname, no open ports). SQLite, so no database server.

nginx serves `/static/` and `/media/branding/` from disk. It deliberately does
**not** serve `/media/staff_photos/` — those go through Django so that signing in
is required to view them. Do not add a blanket `location /media/` block back.

Assumes: Ubuntu 24.04, app at `/home/mozart/apps/attendance` (gunicorn on 127.0.0.1:8002), hostname `attendance.falfruitnepal.com`.
Change paths/names to taste.

---

## 1. System packages
```bash
sudo apt update
sudo apt install -y python3-venv python3-pip nginx git
```

## 2. App user + code
```bash
sudo useradd --system --home /home/mozart/apps/attendance --shell /usr/sbin/nologin attendance
sudo mkdir -p /home/mozart/apps/attendance
sudo chown attendance:www-data /home/mozart/apps/attendance
sudo -u attendance git clone https://github.com/Mozart-X/falfruit-attendance.git /home/mozart/apps/attendance
cd /home/mozart/apps/attendance
sudo -u attendance python3 -m venv venv
sudo -u attendance venv/bin/pip install -r requirements.txt
```

## 3. Environment
```bash
sudo -u attendance cp deploy/env.example .env
sudo -u attendance python3 -c "import secrets; print(secrets.token_urlsafe(64))"   # paste into .env
sudo -u attendance nano .env        # set DJANGO_SECRET_KEY, keep DEBUG=0
sudo chmod 600 .env
```

## 4. Database, static, admin
```bash
sudo -u attendance venv/bin/python manage.py migrate
sudo -u attendance venv/bin/python manage.py collectstatic --noinput
sudo -u attendance venv/bin/python manage.py createsuperuser   # your admin login
# media/ and logs/ are created on first use; make sure the app user owns them:
sudo -u attendance mkdir -p media logs
```

## 5. gunicorn service
```bash
sudo cp deploy/gunicorn.service /etc/systemd/system/attendance.service
sudo systemctl daemon-reload
sudo systemctl enable --now attendance
sudo systemctl status attendance --no-pager      # should be active (running)
```

## 6. nginx site
```bash
sudo cp deploy/nginx-attendance.conf /etc/nginx/sites-available/attendance
sudo ln -s /etc/nginx/sites-available/attendance /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

## 7. Named Cloudflare tunnel (permanent hostname)
```bash
# install cloudflared once
curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared
sudo chmod +x /usr/local/bin/cloudflared

cloudflared tunnel login                                   # opens a browser link, pick falfruitnepal.com
cloudflared tunnel create attendance                        # note the UUID it prints
cloudflared tunnel route dns attendance attendance.falfruitnepal.com

sudo mkdir -p /etc/cloudflared
sudo cp deploy/cloudflared-config.yml /etc/cloudflared/config.yml
sudo mv ~/.cloudflared/<UUID>.json /etc/cloudflared/
sudo nano /etc/cloudflared/config.yml                       # put the UUID in both lines
sudo cloudflared service install
sudo systemctl enable --now cloudflared
```

Open **https://attendance.falfruitnepal.com** — you should get the sign-in page.

---

## Updating later
```bash
cd /home/mozart/apps/attendance
sudo -u attendance git pull
sudo -u attendance venv/bin/pip install -r requirements.txt
sudo -u attendance venv/bin/python manage.py migrate
sudo -u attendance venv/bin/python manage.py collectstatic --noinput
sudo systemctl restart attendance
```

## Must-do once live
- **Change / remove the demo logins** (`ram`, `sita`, the seeded staff) in /admin/.
- **Set each branch's real GPS** by typing lat/lon on the Branches page or in /admin/
  (right-click the spot in Google Maps to copy the numbers). There is no on-phone
  "set to my current spot" button — that caused a branch to be moved by accident.
- **Back up the data nightly** — `db.sqlite3` + `media/` are the whole record:
  ```bash
  # deploy/backup.sh works out its own paths, snapshots SQLite safely (WAL),
  # includes media/, verifies the copy opens, and keeps 30 days.
  sudo ln -s "$PWD/deploy/backup.sh" /etc/cron.daily/attendance-backup
  chmod +x deploy/backup.sh
  ./deploy/backup.sh          # run once by hand and read the output

  # An earlier snippet here hardcoded /home/mozart/apps/attendance. On a checkout anywhere
  # else it silently backed up nothing, so nothing is hardcoded now.
  ```

## Diagnostics
- Rejected check-ins and branch edits are logged: `tail -f /home/mozart/apps/attendance/logs/clock.log`
- Branch coordinates + recent punches + who-changed-a-branch:
  `sudo -u attendance venv/bin/python manage.py geofence_report`
- App logs: `sudo journalctl -u attendance -f`

## Notes
- SQLite is single-writer; fine for a few dozen staff. WAL + a 20s busy timeout are
  already set. Move to Postgres only if you outgrow it.
- Do not open nginx :80 to the public internet — reach it only through the tunnel.

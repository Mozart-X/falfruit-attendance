## Proprietary Software License

**Copyright © 2026 Mozart-X. All Rights Reserved.**

This software is publicly available for viewing and educational inspection purposes only.

### Permitted

- Viewing and reading the source code.
- Exploring the software architecture for evaluation.
- Referencing this repository as a portfolio project.

### Prohibited Without Prior Written Permission

- Copying or reproducing the source code.
- Modifying or creating derivative works.
- Redistributing or republishing the software.
- Deploying, hosting, or using the software in production.
- Commercial or private use.
- Incorporating any portion of this software into another project.

---

No license or other rights are granted by making this repository publicly accessible.

Any unauthorized use, reproduction, modification, or distribution is prohibited.

For commercial licensing, deployment permissions, or other usage requests, contact the repository owner through GitHub.

**All rights reserved.**

# Multi Brance Attendance

Seamless: worker signs in once (browser saves the password), stays logged in ~90 days,
grants location once, then it's one tap to punch. The geofence is checked **on the server**,
so it can't be faked by editing the page. Hours sum each In→Out block and drop breaks;
+5 min setup credit once per day; overtime vs an 8h duty.

## Run the trial
    pip install -r requirements.txt   # Python 3.14 needs Django 6; 4.2/5.x crash in the admin
    python manage.py migrate
    python manage.py seed
    python manage.py runserver 0.0.0.0:8000

Or just double-click **run.bat** (LAN only, no phone GPS) or **run-https.bat**
(starts a free Cloudflare tunnel and prints an https:// address — open THAT on
phones; it's the only way a phone will show the location permission popup, and
it also enables "install on home screen"). run-https.bat needs cloudflared once:
`winget install --id Cloudflare.cloudflared`.

### Logins
- admin / admin123   (head office: sees /clock/summary/, can calibrate a branch on-site, Django admin)
- ram / ram12345     (worker @ Bhaktapur, radius 80 m)
- sita / sita12345   (worker @ Lalitpur)

## First thing to do
Seed branches use placeholder Kathmandu coords. To set a real branch centre: log in as `admin`
AT the branch on your phone and tap "Set this branch to my current spot", OR edit lat/lon/radius
in /admin/. Radius default 80 m widen if your GPS-accuracy test showed big indoor drift.

## Pages
- /login/               sign in (password-save friendly)
- /clock/               worker punch page (geofence + one-tap In/Out + today's hours)
- /clock/branches/      head office: branch cards → staff list → worker month sheet
- /clock/summary/       head office: daily table (one row per worker per day)
- /clock/monthly/       head office: monthly rollup (one row per worker)
- /admin/               raw data editor: fix punches, add users/branches

## Code map (what lives where)
    attendance_trial/settings.py   config; pay policy numbers (DUTY_MINUTES, SETUP_CREDIT_MIN); prod env vars
    clock/models.py                the 3 tables: Branch, WorkerProfile, Punch
    clock/geo.py                   GPS distance math only
    clock/hours.py                 ALL pay rules: sessions, breaks, setup credit, overtime, month rollups
    clock/views/worker.py          what a worker's phone talks to (punch page + punch/calibrate API)
    clock/views/reports.py         head-office pages (daily, monthly, branch drill-down)
    clock/views/_common.py         staff-only guard + month navigation helpers
    clock/urls.py                  URL map
    clock/templates/clock/         base.html holds the whole look; reports/ = head-office pages
    clock/management/commands/seed.py   demo data (safe to re-run; never resets passwords)
    clock/tests.py                 test suite run:  python manage.py test clock

Rule of thumb: pay rules change in hours.py + settings.py; looks change in
base.html; new report pages go in views/reports.py + templates/clock/reports/.

## Connecting to your existing site
Copy the `clock` app into your project, add `'clock'` to INSTALLED_APPS, include `clock.urls`,
add the auth login/logout urls, copy the SESSION_* and policy settings, then makemigrations.
Assign each worker a WorkerProfile (user + branch). That's it.

## Production (behind Cloudflare Tunnel)
1. Change every seeded password first:
       python manage.py changepassword admin      (and ram, sita — or delete them and add real staff in /admin/)
2. Set the environment, collect static files, and serve with waitress (Windows-friendly):
       $env:DJANGO_SECRET_KEY = "<long random string>"
       $env:DJANGO_DEBUG = "0"
       $env:DJANGO_ALLOWED_HOSTS = "attend.yourdomain.com"
       $env:DJANGO_CSRF_TRUSTED_ORIGINS = "https://attend.yourdomain.com"
       python manage.py collectstatic --noinput
       waitress-serve --listen=127.0.0.1:8000 attendance_trial.wsgi:application
3. Point your cloudflared tunnel at http://127.0.0.1:8000. HTTPS comes from Cloudflare,
   which is what makes phone geolocation work. Without DJANGO_CSRF_TRUSTED_ORIGINS set to
   your https:// domain, every punch/login POST will be rejected with a CSRF error.
4. Back up db.sqlite3 regularly (it is the whole attendance record).

Server-side guarantees: HARD geofence a punch without a verified position inside the
branch radius is rejected outright (never recorded); punches alternate In→Out (double-taps
rejected); forgotten checkouts surface as "no OUT" in the reports. Device problems or a
missed day are fixed by head office on the worker's sheet ("Add / fix attendance").

## Honest limits (browser geofencing)
- Not background: the worker opens the page and taps. No native app = no auto-punch.
- The geofence is HARD: outside the radius (or without location) the punch is refused.
  Indoor GPS drift can therefore block a real worker test accuracy on-site and widen
  the branch radius if that happens; head office can always add the day manually.
- Spoofable with fake-GPS apps: GPS proves the phone claims to be there, not that it is.
  Pair with a branch device or spot-checks if cheating matters.

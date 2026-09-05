import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# Prod: set DJANGO_SECRET_KEY, DJANGO_DEBUG=0, DJANGO_ALLOWED_HOSTS=attend.example.com,
# DJANGO_CSRF_TRUSTED_ORIGINS=https://attend.example.com   (see README "Production")
_DEV_SECRET = "trial-only-change-this-in-production"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", _DEV_SECRET)
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
if not DEBUG and SECRET_KEY == _DEV_SECRET:
    raise ImproperlyConfigured("Production needs DJANGO_SECRET_KEY set (see README).")
_HOSTS_ENV = os.environ.get("DJANGO_ALLOWED_HOSTS", "").strip()
if not DEBUG and not _HOSTS_ENV:
    # Same reasoning as SECRET_KEY above: silently falling back to "*" in
    # production accepts any Host header, which is what makes cache poisoning
    # and password-reset host spoofing possible. Fail loudly at boot instead.
    raise ImproperlyConfigured("Production needs DJANGO_ALLOWED_HOSTS set (see README).")
ALLOWED_HOSTS = [h.strip() for h in (_HOSTS_ENV or "*").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

# Quick-share tunnels hand out a RANDOM https://xxxx.trycloudflare.com host that
# changes every time run-https.bat starts. Django rejects any HTTPS POST whose
# Origin isn't trusted, so without these wildcards every single login and punch
# through a tunnel died with "CSRF verification failed". Wildcards are safe here
# because a CSRF token is still required — this only stops Django refusing the
# request before it ever checks the token.
# Only a leading "*." is a valid wildcard here, and plain-http LAN access needs
# no entry at all — Django skips the origin check for non-HTTPS requests.
#
# DEBUG only. These are demo-tunnel conveniences, and a real deployment has a
# real hostname; leaving them on in production trusted every origin under four
# domains that anyone can get a subdomain of, for nothing in return.
if DEBUG:
    CSRF_TRUSTED_ORIGINS += [
        "https://*.trycloudflare.com",
        "https://*.ngrok-free.app",
        "https://*.ngrok.io",
        "https://*.loca.lt",
    ]

# trust the tunnel/proxy's X-Forwarded-Proto so https is detected correctly
# (harmless locally — the header simply isn't there); without this, login
# POSTs through an HTTPS tunnel fail Django's CSRF origin check
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True                 # safe: proxy header above tells Django it's HTTPS
    SECURE_HSTS_SECONDS = 31536000             # 1 year; scoped to this host only (no subdomains/preload)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "clock",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "attendance_trial.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    # DIRS is searched before APP_DIRS, which is the only way to override
    # admin/base_site.html: django.contrib.admin is ahead of clock in
    # INSTALLED_APPS, and it must stay there so auth.admin claims User first
    # (clock/admin.py unregisters it afterwards to add the purge action).
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "clock.context.nav_badges",
        "clock.context.bs_calendar",
        "clock.context.site",
    ]},
}]

# friendly page instead of Django's bare "CSRF verification failed" wall
CSRF_FAILURE_VIEW = "clock.views.csrf_failure"
WSGI_APPLICATION = "attendance_trial.wsgi.application"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": BASE_DIR / "db.sqlite3",
    # WAL lets reports read while a punch is being written instead of hitting
    # "database is locked"; the timeout absorbs a burst of shift-change punches.
    "OPTIONS": {"timeout": 20, "init_command": "PRAGMA journal_mode=WAL;"},
}}

# Head office sets worker passwords by hand (no email = no self-service reset),
# so keep the rules light but stop the genuinely dangerous ones.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 6}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kathmandu"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Shared across gunicorn workers, on purpose. The login throttle
# (clock/throttle.py) counts failures here, and the default in-memory cache is
# per-process — with 3 workers a guesser would get 3x the allowance and the
# count would reset on every restart. A file cache is slower than memory and
# entirely fast enough for what it holds.
CACHES = {"default": {
    "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
    "LOCATION": str(BASE_DIR / ".cache"),
    "TIMEOUT": 300,
    "OPTIONS": {"MAX_ENTRIES": 1000},
}}

# --- seamless login: stay logged in ~90 days, renew on activity ---
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"   # role-based: staff -> dashboard, worker -> punch
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 90
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_SAVE_EVERY_REQUEST = True

# --- attendance policy ---
# Duty length, setup credit, punch gap and the punch reveal delay are NOT here
# any more: head office edits them in Django admin under "Site settings", which
# also holds the logos and company name. See clock/models.py:SiteSettings.

# --- logging ---
# Rejected punches used to vanish (the hard fence returns an error, saves nothing),
# and branch coordinate changes left no trace. Both now write here, so "why can't
# they check in" and "who moved the branch" are answerable. Tail logs/clock.log.
_LOG_DIR = BASE_DIR / "logs"
_LOG_DIR.mkdir(exist_ok=True)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"clock": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {
        "clock_file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(_LOG_DIR / "clock.log"),
            "maxBytes": 2 * 1024 * 1024, "backupCount": 5,
            "formatter": "clock", "encoding": "utf-8",
        },
        "console": {"class": "logging.StreamHandler", "formatter": "clock"},
    },
    "loggers": {
        # clock.punch (rejections) and clock.audit (branch changes)
        "clock": {"handlers": ["clock_file", "console"], "level": "INFO", "propagate": False},
    },
}

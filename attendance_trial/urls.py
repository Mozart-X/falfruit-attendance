from django.conf import settings
from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.urls import path, include, re_path
from django.contrib.auth import views as auth_views
from django.views.static import serve

from clock.views import BrandedLoginView, manifest, service_worker, home

urlpatterns = [
    path("", home, name="home"),
    path("manifest.webmanifest", manifest, name="manifest"),
    path("sw.js", service_worker, name="sw"),
    path("admin/", admin.site.urls),
    # BrandedLoginView, not LoginView: Django's own sets `site` in the context
    # and blanked our branding on this one page. See clock/views/auth.py.
    path("login/", BrandedLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("clock/", include("clock.urls")),

    # Uploads (logos, staff photos) are served in production too, not just DEBUG.
    # WhiteNoise can't do this job: it indexes files once at startup, so a logo
    # uploaded from the admin would 404 until the next restart. Django's serve()
    # reads from disk per request, which is what runtime uploads need. The usual
    # "don't do this in production" warning is about high-traffic static assets;
    # here it is a handful of small images on an internal tool, and it supports
    # conditional GET so repeat views come back 304.
    #
    # Split by who may look. Branding has to stay public — the sign-in page and
    # the PWA manifest are both fetched before anyone has logged in. Staff photos
    # are not branding: they were readable by anyone who could guess
    # /media/staff_photos/<user id>.jpg, and the ids are sequential, so the whole
    # gallery was one for-loop away. Everything that is not branding now needs a
    # session.
    re_path(r"^media/(?P<path>branding/.*)$", serve,
            {"document_root": settings.MEDIA_ROOT}),
    re_path(r"^media/(?P<path>.*)$", login_required(serve),
            {"document_root": settings.MEDIA_ROOT}),
]

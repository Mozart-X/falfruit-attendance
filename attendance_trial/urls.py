from django.conf import settings
from django.contrib import admin
from django.urls import path, include, re_path
from django.contrib.auth import views as auth_views
from django.views.static import serve

from clock.views import manifest, service_worker, home

urlpatterns = [
    path("", home, name="home"),
    path("manifest.webmanifest", manifest, name="manifest"),
    path("sw.js", service_worker, name="sw"),
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(template_name="clock/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("clock/", include("clock.urls")),

    # Uploads (logos, staff photos) are served in production too, not just DEBUG.
    # WhiteNoise can't do this job: it indexes files once at startup, so a logo
    # uploaded from the admin would 404 until the next restart. Django's serve()
    # reads from disk per request, which is what runtime uploads need. The usual
    # "don't do this in production" warning is about high-traffic static assets;
    # here it is a handful of small images on an internal tool, and it supports
    # conditional GET so repeat views come back 304.
    re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
]

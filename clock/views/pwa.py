"""PWA plumbing: the manifest and a minimal service worker.

Together with the icons in clock/static/clock/ these make the site
installable on a phone's home screen (Android shows our install button,
iPhone uses Share -> Add to Home Screen). Only works over HTTPS —
same rule as geolocation.
"""
from django.http import HttpResponse, JsonResponse
from django.templatetags.static import static

from ..models import SiteSettings


def manifest(request):
    """Home-screen install metadata. Name and icon come from Site settings, so
    head office rebrands the installed app without a deploy."""
    cfg = SiteSettings.load()
    if cfg.app_icon:
        # one uploaded square icon covers both sizes — browsers scale it down
        icons = [
            {"src": cfg.app_icon.url, "sizes": "192x192", "type": "image/png"},
            {"src": cfg.app_icon.url, "sizes": "512x512", "type": "image/png",
             "purpose": "any maskable"},
        ]
    else:
        icons = [
            {"src": static("clock/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("clock/icon-512.png"), "sizes": "512x512", "type": "image/png",
             "purpose": "any maskable"},
        ]
    return JsonResponse({
        "name": f"{cfg.company_name} {cfg.app_name}".strip(),
        "short_name": cfg.app_name or "Attendance",
        "start_url": "/clock/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#0f1720",
        "theme_color": "#0f1720",
        "icons": icons,
    }, content_type="application/manifest+json")


def service_worker(request):
    # minimal on purpose: no offline caching (punches must hit the server),
    # just enough for the app to be installable everywhere
    js = ('self.addEventListener("install",e=>self.skipWaiting());'
          'self.addEventListener("activate",e=>self.clients.claim());'
          'self.addEventListener("fetch",()=>{});')
    return HttpResponse(js, content_type="application/javascript")

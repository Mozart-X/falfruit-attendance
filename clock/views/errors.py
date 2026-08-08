"""Friendly replacement for Django's bare "CSRF verification failed" wall.

Order of preference: never get here at all (clock.html reads the live cookie at
send time), then answer in the caller's own language, and only show a page when
the browser genuinely cannot hold a cookie.
"""
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme


def _wants_json(request):
    return (request.headers.get("x-requested-with") == "XMLHttpRequest"
            or "application/json" in (request.content_type or "")
            or "application/json" in request.headers.get("accept", ""))


def csrf_failure(request, reason=""):
    """Wired up via CSRF_FAILURE_VIEW in settings.py.

    `reason` is Django's internal English string -- it belongs in the server log,
    not in front of a worker, so it is deliberately not passed to the template.
    """
    # An HTML wall made the punch page report "No connection - not saved", which
    # is a lie: the server answered, the JS just could not parse it.
    if _wants_json(request):
        return JsonResponse(
            {"ok": False,
             "error": "Your session moved on. Reload the page and try again."},
            status=403)

    # A normal form post: send them back to a freshly rendered page, which comes
    # with a live token, rather than an error they cannot act on. The marker sits
    # in the referrer, so a second failure falls through to the page instead of
    # redirecting for ever when cookies are genuinely blocked.
    back = request.META.get("HTTP_REFERER") or ""
    if request.method == "POST" and "_csrf=1" not in back:
        if not url_has_allowed_host_and_scheme(
                back, allowed_hosts={request.get_host()},
                require_https=request.is_secure()):
            back = reverse("login")
        back += "&_csrf=1" if "?" in back else "?_csrf=1"
        return redirect(back)

    return render(request, "clock/csrf.html", status=403)

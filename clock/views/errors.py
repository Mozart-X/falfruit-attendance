"""Friendly replacement for Django's bare "CSRF verification failed" wall.

A worker hits this when their phone kept the sign-in page open for days and the
token behind it expired, or when the browser is blocking cookies. Neither is
something they can act on if all they see is a 403 stack of jargon — so give
them one button that reloads a fresh form.
"""
from django.shortcuts import render


def csrf_failure(request, reason=""):
    """Wired up via CSRF_FAILURE_VIEW in settings.py.

    `reason` is Django's internal English string — it belongs in the server log,
    not in front of a worker, so it is deliberately not passed to the template.
    """
    return render(request, "clock/csrf.html", status=403)

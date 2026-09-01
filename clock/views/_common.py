"""Small helpers shared by all views: the staff guard and month navigation.

All months in URLs and on screen are Bikram Sambat (see clock/nepdate.py).
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from .. import nepdate


def staff_required(view):
    """Login + is_staff, else 403. Every head-office page wears this."""
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_staff:
            return HttpResponseForbidden("Head office only.")
        return view(request, *args, **kwargs)
    return wrapper


def worker_required(view):
    """Login + NOT head office. Admins have no business on the check-in screen —
    they're bounced to their dashboard. Keeps the two roles fully apart: admin
    accounts do admin, staff accounts check in. (For JSON APIs, check
    request.user.is_staff inline and return a 403 instead — a redirect would be
    silently followed by fetch.)"""
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if request.user.is_staff:
            return redirect("dashboard")
        return view(request, *args, **kwargs)
    return wrapper


def month_params(request):
    """?y=&m= (BS) from the URL, falling back to the current BS month on junk."""
    ty, tm = nepdate.today_bs()
    try:
        y = int(request.GET.get("y", ty))
        m = int(request.GET.get("m", tm))
    except ValueError:
        y, m = ty, tm
    if not (1 <= m <= 12 and nepdate.YEAR_MIN <= y <= nepdate.YEAR_MAX):
        y, m = ty, tm
    return y, m


def post_bs_date(request, prefix="date"):
    """Read a BS date submitted as <prefix>_y/_m/_d -> AD date, or None."""
    return nepdate.parse_bs(request.POST.get(f"{prefix}_y"),
                            request.POST.get(f"{prefix}_m"),
                            request.POST.get(f"{prefix}_d"))


def month_nav(y, m):
    """Template context for the ‹ prev / Asar 2083 / next › bar (BS)."""
    prev_y, prev_m = (y - 1, 12) if m == 1 else (y, m - 1)
    next_y, next_m = (y + 1, 1) if m == 12 else (y, m + 1)
    return {"month_name": nepdate.month_name(m), "year": y, "month": m,
            "prev_y": prev_y, "prev_m": prev_m, "next_y": next_y, "next_m": next_m}

"""Template context processors (globals available in every template)."""
from . import nepdate
from .models import AttendanceRequest, WorkerProfile


def nav_badges(request):
    """Sidebar Requests badge = pending attendance + pending device changes.
    Only for signed-in head office."""
    user = getattr(request, "user", None)
    if user and user.is_authenticated and user.is_staff:
        n = (AttendanceRequest.objects.filter(status="P").count()
             + WorkerProfile.objects.exclude(pending_device_id="").count())
        return {"pending_requests": n}
    return {}


def bs_calendar(request):
    """Static Bikram Sambat picker data (precomputed strings — negligible cost)."""
    return {
        "BS_DAYS_JSON": nepdate.DAYS_JSON,
        "BS_MONTHS_JSON": nepdate.MONTHS_JSON,
        "BS_TODAY_JSON": nepdate.today_bs_parts(),
        "BS_YMIN": nepdate.PICK_MIN,
        "BS_YMAX": nepdate.PICK_MAX,
    }

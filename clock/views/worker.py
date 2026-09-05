"""What a worker's phone talks to: the punch page and the punch API.

Security decisions made HERE, not in the browser:
- HARD geofence: a punch without a verified position inside the branch
  radius is REJECTED (not recorded). Device problems => head office adds
  the day manually on the worker's sheet, or the worker uses another phone.
- punches must alternate IN -> OUT (double-taps and stale pages get 409),
- a second punch inside the configured minimum gap gets 429.
"""
import json
import logging

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from ..geo import haversine_m
from ..hours import day_summary
from ..models import Punch, SiteSettings
from ._common import worker_required

logger = logging.getLogger("clock.punch")


# Characters that must not appear raw inside a <script> block: "<" can start
# a closing tag, and U+2028/U+2029 are line terminators to a JS parser but
# not to json.dumps, which leaves them literal.
_JS_ESCAPES = {
    "<": "\\u003c", ">": "\\u003e", "&": "\\u0026",
    "\u2028": "\\u2028", "\u2029": "\\u2029",
}


def _js_json(obj):
    """json.dumps for embedding directly in a <script> block.

    Escapes the characters that can end the block or break the parser, so a
    branch name is data no matter what head office types into it.
    """
    out = json.dumps(obj)
    for ch, esc in _JS_ESCAPES.items():
        out = out.replace(ch, esc)
    return out


def _today_punches(user):
    return list(user.punches.filter(at__date=timezone.localdate()))


def _no_admin_punch(request):
    """Admin accounts must never check in. Guard the JSON APIs (a redirect would
    be silently followed by fetch)."""
    if request.user.is_staff:
        return JsonResponse(
            {"ok": False, "error": "Admin accounts don't check in. Use a staff account."},
            status=403)
    return None


@login_required
def home(request):
    """Role-based landing: head office runs the dashboard, workers punch."""
    return redirect("dashboard" if request.user.is_staff else "clock")


@worker_required
def clock(request):
    """The one page a worker sees: distance, one button, hours so far.

    Staff/admin accounts are redirected to their dashboard — the check-in screen
    is for workers only. Regular workers may get more than one branch in
    `fences`, and the page names whichever one they're standing in.
    """
    prof = getattr(request.user, "profile", None)
    cfg = SiteSettings.load()
    today = _today_punches(request.user)
    s = day_summary(today)
    options = prof.allowed_branches() if prof else []
    # where they punched in today, so the header keeps naming that branch even
    # if GPS drifts out of range mid-shift
    open_branch = next((p.branch for p in reversed(today) if p.kind == "IN" and p.branch), None)
    return render(request, "clock/clock.html", {
        "branch": open_branch or (prof.branch if prof else None),
        # This lands inside a <script> block via |safe, and json.dumps does not
        # escape "<". A branch named "</script>..." therefore closed the block
        # and ran whatever followed. Escaping the three characters that can start
        # a tag keeps it valid JSON and inert as HTML.
        "fences": _js_json([
            {"id": b.id, "name": b.name, "lat": b.lat, "lon": b.lon, "r": b.radius_m}
            for b in options]),
        "n_fences": len(options),
        "home_id": prof.branch_id if prof else None,
        "worked_min": int(round(s["total_min"])),
        "is_open": s["open"],
        "cooldown": cfg.punch_gap_sec,
        "reveal_ms": cfg.reveal_ms,
        "gps_max_acc": cfg.gps_max_accuracy_m,
        "punch_name": prof.punch_name if prof else request.user.username,
        "photo": prof.photo if prof and prof.photo else None,
    })


@worker_required
def profile(request):
    """Worker edits their own nickname and photo (shown on their punch page)."""
    prof = getattr(request.user, "profile", None)
    if prof is None:
        return redirect("clock")
    if request.method == "POST":
        prof.nickname = (request.POST.get("nickname") or "").strip()[:60]
        f = request.FILES.get("photo")
        if f:
            if f.size > 4 * 1024 * 1024:
                return render(request, "clock/profile.html", {"prof": prof, "err": "Photo must be under 4 MB."})
            try:
                from PIL import Image
                Image.open(f).verify()
                f.seek(0)
            except Exception:
                return render(request, "clock/profile.html", {"prof": prof, "err": "That file isn't a readable image."})
            prof.photo = f
        prof.save()
        return redirect(f"{reverse('profile')}?ok=1")
    return render(request, "clock/profile.html", {"prof": prof, "sent": request.GET.get("ok")})


def check_device(prof, dev):
    """One-device binding — READ ONLY except the harmless first-device bind.
    Returns: 'ok' (registered / matches), 'pending' (already requested),
    or 'new' (unregistered — needs the worker to press Request). It never
    auto-sends a request; that only happens on the explicit button."""
    dev = (dev or "")[:64]
    if not dev or not prof:
        return "ok"                       # no token / no profile -> don't block
    if not prof.device_id:
        prof.device_id = dev              # first ever device becomes primary, silently
        prof.save(update_fields=["device_id"])
        return "ok"
    if dev == prof.device_id:
        return "ok"
    if prof.pending_device_id == dev:
        return "pending"
    return "new"


def _dev(request):
    try:
        return str(json.loads(request.body or "{}").get("device") or "")
    except json.JSONDecodeError:
        return ""


@login_required
@require_POST
def device_check(request):
    """Worker's page asks 'is this device registered?' — no side effects."""
    blocked = _no_admin_punch(request)
    if blocked:
        return blocked
    prof = getattr(request.user, "profile", None)
    if not prof:
        return JsonResponse({"status": "ok"})
    return JsonResponse({"status": check_device(prof, _dev(request))})


@login_required
@require_POST
def device_request(request):
    """Worker explicitly asks head office to register THIS device."""
    blocked = _no_admin_punch(request)
    if blocked:
        return blocked
    prof = getattr(request.user, "profile", None)
    dev = _dev(request)
    if not prof or not dev:
        return JsonResponse({"ok": False}, status=400)
    if dev == prof.device_id:
        return JsonResponse({"ok": True, "status": "ok"})
    prof.pending_device_id = dev[:64]
    prof.pending_device_at = timezone.now()
    prof.save(update_fields=["pending_device_id", "pending_device_at"])
    return JsonResponse({"ok": True, "status": "pending"})


def nearest_branch(options, lat, lon, prefer_id=None):
    """Which of these branches is the worker standing in?

    Returns (branch, distance) when inside one, else (None, (closest, distance))
    so the caller can name the branch they're nearest to. Takes the already-
    fetched branch list — the caller needs it anyway, and re-querying per punch
    would be wasted work.

    Resolution order:
      1. their home branch, if they are inside its fence (prefer_id) — so a
         worker at their own branch is always recorded there, even when a
         neighbouring branch's fence happens to overlap and is marginally nearer
      2. otherwise the CLOSEST fence they are inside, which is what makes
         walking into another branch just work with no extra step
    """
    inside = None
    preferred = None
    closest = None
    for b in options:
        d = haversine_m(lat, lon, b.lat, b.lon)
        if closest is None or d < closest[1]:
            closest = (b, d)
        if d <= b.radius_m:
            if b.id == prefer_id:
                preferred = (b, d)
            if inside is None or d < inside[1]:
                inside = (b, d)
    return preferred or inside or (None, closest)


@login_required
@require_POST
def punch(request):
    """JSON API: {kind: IN|OUT, lat, lon, device} -> records the punch or 409s."""
    blocked = _no_admin_punch(request)
    if blocked:
        return blocked
    prof = getattr(request.user, "profile", None)
    cfg = SiteSettings.load()
    gap = cfg.punch_gap_sec
    try:
        data = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        data = {}
    kind = data.get("kind")
    if kind not in ("IN", "OUT"):
        return JsonResponse({"ok": False, "error": "Bad request."}, status=400)
    if prof and check_device(prof, str(data.get("device") or "")) != "ok":
        return JsonResponse({"ok": False, "error": "This device isn't registered — send a registration request and wait for head office."}, status=403)
    try:
        lat = float(data["lat"]) if data.get("lat") is not None else None
        lon = float(data["lon"]) if data.get("lon") is not None else None
    except (TypeError, ValueError):
        lat = lon = None
    try:
        # the phone's own margin of error for this fix, in metres
        acc = float(data["acc"]) if data.get("acc") is not None else None
    except (TypeError, ValueError):
        acc = None

    with transaction.atomic():
        today_qs = Punch.objects.select_for_update().filter(
            user=request.user, at__date=timezone.localdate())
        punches = list(today_qs.order_by("at"))
        is_open = bool(punches) and punches[-1].kind == "IN"
        if (kind == "IN" and is_open) or (kind == "OUT" and not is_open):
            s = day_summary(punches)
            return JsonResponse({
                "ok": False,
                "error": "Already checked in." if is_open else "Not checked in.",
                "is_open": is_open,
                "worked_min": int(round(s["total_min"])),
            }, status=409)
        # accidental fast taps: refuse a punch right after the previous one
        if punches and (timezone.now() - punches[-1].at).total_seconds() < gap:
            s = day_summary(punches)
            return JsonResponse({
                "ok": False,
                "error": f"Too soon — wait {gap} seconds.",
                "is_open": is_open,
                "worked_min": int(round(s["total_min"])),
            }, status=429)

        # HARD geofence: reject anything not verified inside a branch fence
        if prof is None:
            return JsonResponse({"ok": False,
                "error": "No employee record — contact head office."}, status=403)
        options = prof.allowed_branches()
        if not options:
            return JsonResponse({"ok": False,
                "error": "No branch location is set up yet — contact head office."}, status=403)
        if lat is None or lon is None:
            return JsonResponse({"ok": False,
                "error": "Turn on location to check in or out."}, status=403)
        # Judge the FIX before the position: on a reading this vague, landing
        # inside the fence is luck, not proof. Only a KNOWN-bad reading is
        # refused -- a missing acc means an old cached page (this is a PWA),
        # and locking those workers out on deploy day would be worse.
        if cfg.gps_max_accuracy_m and acc is not None and acc > cfg.gps_max_accuracy_m:
            logger.warning("REJECT accuracy: %s %s at (%s,%s) acc=%sm > limit %sm",
                           request.user.username, kind, lat, lon, round(acc), cfg.gps_max_accuracy_m)
            return JsonResponse({"ok": False,
                "error": f"Your phone isn't sure where you are (\u00b1{round(acc)} m). "
                         "Wait a few seconds, or step near a window, then try again."},
                status=403)
        branch, dist = nearest_branch(options, lat, lon, prefer_id=prof.branch_id)
        if branch is None:
            near, near_d = dist
            spread = ", ".join(
                f"{b.name}={round(haversine_m(lat, lon, b.lat, b.lon))}m/r{b.radius_m}"
                for b in options)
            logger.warning("REJECT far: %s %s at (%s,%s) acc=%s | %s",
                           request.user.username, kind, lat, lon,
                           round(acc) if acc is not None else "?", spread)
            return JsonResponse({"ok": False,
                "error": f"You're {round(near_d)} m from {near.name} — "
                         f"you need to be within {near.radius_m} m. Go inside to check in."},
                status=403)
        Punch.objects.create(user=request.user, branch=branch, kind=kind,
                             lat=lat, lon=lon, distance_m=dist, accuracy_m=acc,
                             flagged=False)

    s = day_summary(_today_punches(request.user))
    return JsonResponse({
        "ok": True, "kind": kind,
        "at": timezone.localtime().strftime("%I:%M %p").lstrip("0"),
        "distance": round(dist),
        "branch": branch.name,
        "worked_min": int(round(s["total_min"])),
        "is_open": s["open"],
    })

# Branch coordinates are set ONLY by admin, by typing lat/lon in the admin panel
# or the Branches page. There is deliberately NO GPS "set to my current spot" —
# a one-tap button on the phone silently overwrote branches with the wrong
# location, which is exactly the bug this removes.

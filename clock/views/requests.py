"""Attendance requests: a worker asks head office to record a day they
couldn't punch (dead phone, no signal, forgot). Head office approves —
which writes real punches — or rejects. Nothing is auto-trusted.
"""
from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from .. import nepdate
from ..models import AttendanceRequest, WorkerProfile
from ._common import staff_required, post_bs_date
from .manage import apply_manual_day


def _t(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%H:%M").time()
    except ValueError:
        return None


def _mine(user):
    rows = []
    for r in user.requests.all()[:10]:
        rows.append({"date": nepdate.bs_str(r.date), "status": r.get_status_display(),
                     "st": r.status, "in": r.time_in, "out": r.time_out, "reason": r.reason})
    return rows


@login_required
def request_attendance(request):
    """Worker-facing form to file a request; also lists the worker's own."""
    prof = getattr(request.user, "profile", None)
    # regular staff can work at any branch, so they must be able to say which
    branch_options = prof.allowed_branches() if prof and prof.is_multi_branch else []
    if request.method == "POST":
        ctx = {"mine": _mine(request.user), "branches": branch_options}
        d = post_bs_date(request)
        if d is None:
            ctx["err"] = "Pick a valid date."; return render(request, "clock/request.html", ctx)
        if d > timezone.localdate():
            ctx["err"] = "That's a future date."; return render(request, "clock/request.html", ctx)
        t_in, t_out = _t(request.POST.get("time_in")), _t(request.POST.get("time_out"))
        if not t_in and not t_out:
            ctx["err"] = "Enter a check-in time, check-out time, or both."
            return render(request, "clock/request.html", ctx)

        # Check it against the same rules approval will use, so the worker is
        # told now instead of head office hitting a dead end days later.
        ok, why = apply_manual_day(
            request.user, d,
            t_in.strftime("%H:%M") if t_in else "",
            t_out.strftime("%H:%M") if t_out else "",
            commit=False)
        if not ok:
            ctx["err"] = why
            return render(request, "clock/request.html", ctx)

        if AttendanceRequest.objects.filter(user=request.user, date=d, status="P").exists():
            ctx["err"] = ("You already have a request waiting for that day. "
                          "Head office will review it.")
            return render(request, "clock/request.html", ctx)

        picked = None
        if branch_options:
            picked = next((b for b in branch_options
                           if str(b.id) == request.POST.get("branch")), None)
        AttendanceRequest.objects.create(
            user=request.user, branch=picked or (prof.branch if prof else None), date=d,
            time_in=t_in, time_out=t_out,
            reason=(request.POST.get("reason") or "").strip()[:200])
        return redirect(f"{reverse('request_attendance')}?{urlencode({'ok': 1})}")
    return render(request, "clock/request.html", {
        "mine": _mine(request.user), "sent": request.GET.get("ok"),
        "branches": branch_options})


@staff_required
def requests_list(request):
    """Head-office queue: pending first, then recent decisions."""
    def row(r):
        return {"r": r, "name": r.user.profile.name if hasattr(r.user, "profile") else r.user.username,
                "date": nepdate.bs_str(r.date),
                "branch": r.branch.name if r.branch else "—",
                "in": r.time_in, "out": r.time_out}
    qs = AttendanceRequest.objects.select_related("user__profile", "branch")
    pending = [row(r) for r in qs.filter(status="P")]
    recent = [row(r) for r in qs.exclude(status="P")[:25]]
    devices = [{"uid": p.user_id, "name": p.name,
                "branch": p.branch.name if p.branch else "—", "when": p.pending_device_at}
               for p in WorkerProfile.objects.exclude(pending_device_id="")
                                             .select_related("user", "branch")]
    return render(request, "clock/reports/requests.html",
                  {"pending": pending, "recent": recent, "devices": devices})


@staff_required
@require_POST
def device_approve(request, uid):
    prof = get_object_or_404(WorkerProfile, user_id=uid)
    if prof.pending_device_id:
        prof.device_id = prof.pending_device_id      # new phone becomes primary
        prof.pending_device_id = ""
        prof.pending_device_at = None
        prof.save()
    return redirect(f"{reverse('requests_list')}?{urlencode({'ok': f'{prof.name}: new device approved — it is now their only device.'})}")


@staff_required
@require_POST
def device_reject(request, uid):
    prof = get_object_or_404(WorkerProfile, user_id=uid)
    prof.pending_device_id = ""
    prof.pending_device_at = None
    prof.save()
    return redirect(f"{reverse('requests_list')}?{urlencode({'ok': 'Device request rejected — their old device stays.'})}")


@staff_required
@require_POST
def request_approve(request, rid):
    """Approving writes the punches and marks the request, or neither."""
    r = get_object_or_404(AttendanceRequest, pk=rid, status="P")
    name = r.user.profile.name if hasattr(r.user, "profile") else r.user.username
    with transaction.atomic():
        ok, msg = apply_manual_day(
            r.user, r.date,
            r.time_in.strftime("%H:%M") if r.time_in else "",
            r.time_out.strftime("%H:%M") if r.time_out else "",
            branch=r.branch)
        if ok:
            r.status = "A"
            r.decided_by = request.user
            r.decided_at = timezone.now()
            r.save(update_fields=["status", "decided_by", "decided_at"])
    if ok:
        return redirect(f"{reverse('requests_list')}?{urlencode({'ok': f'Approved — {msg}'})}")
    # The day changed after the request was filed (the worker punched, or head
    # office already wrote it in). Say what to do, and where.
    return redirect(f"/clock/worker/{r.user_id}/?{urlencode({
        'err': f"Couldn't approve {name}'s request for {nepdate.bs_str(r.date)}: {msg} "
               f"The request is still waiting — edit the day here, then approve or reject it."})}")


@staff_required
@require_POST
def request_reject(request, rid):
    r = get_object_or_404(AttendanceRequest, pk=rid, status="P")
    r.status = "R"; r.decided_by = request.user; r.decided_at = timezone.now(); r.save()
    return redirect(f"{reverse('requests_list')}?{urlencode({'ok': 'Request rejected.'})}")

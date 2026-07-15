"""Head-office pages. All staff-only (workers get 403).

The drill-down: branches -> branch staff -> one worker's month sheet.
Plus two flat tables: daily (all workers x days) and monthly (all
workers rolled up). No pay math here — that's clock/hours.py.
"""
from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.shortcuts import render, get_object_or_404
from django.utils import timezone

from .. import nepdate
from ..hours import day_summary, day_blocks, fmt_min, fmt_diff, group_by_day, month_totals
from ..models import Punch, Branch, WorkerProfile, AttendanceRequest
from ._common import staff_required, month_params, month_nav

SUMMARY_DAYS = 62   # how far back the daily table goes


@staff_required
def dashboard(request):
    """Landing page: today's staff status at a glance + stat tiles."""
    today = timezone.localdate()
    profiles = list(WorkerProfile.objects.filter(user__is_active=True, user__is_staff=False)
                    .select_related("user", "branch").order_by("branch__name", "user__username"))
    punches_today = defaultdict(list)
    for p in Punch.objects.filter(at__date=today):
        punches_today[p.user_id].append(p)

    rows = []
    n_duty = n_done = n_absent = 0
    for prof in profiles:
        plist = punches_today.get(prof.user_id, [])
        s = day_summary(plist)
        if not plist:
            status = "absent"; n_absent += 1
        elif s["open"]:
            status = "on duty"; n_duty += 1
        else:
            status = "done"; n_done += 1
        rows.append({
            "name": prof.name,
            "initials": prof.name[:2].upper(),
            "branch": prof.branch.name if prof.branch else "—",
            "status": status,
            "hours": fmt_min(s["total_min"]) if plist else "—",
        })

    n_pending = AttendanceRequest.objects.filter(status="P").count()
    tiles = [
        {"label": "Total staff", "value": len(profiles), "cls": "teal"},
        {"label": "On duty now", "value": n_duty, "cls": "blue"},
        {"label": "Checked out", "value": n_done, "cls": "green"},
        {"label": "Not marked", "value": n_absent, "cls": "red"},
        {"label": "Pending requests", "value": n_pending, "cls": "purple"},
    ]
    return render(request, "clock/reports/dashboard.html", {
        "tiles": tiles, "rows": rows, "today_bs": nepdate.bs_str(today),
        "n_pending": n_pending})


@staff_required
def employees(request):
    """Employee PIS: the master list of everyone, across branches."""
    base = WorkerProfile.objects.filter(user__is_staff=False).select_related("user", "branch")
    def row(p):
        return {"uid": p.user_id, "code": p.emp_code or "—", "name": p.name,
                "initials": p.name[:2].upper(), "photo": p.photo if p.photo else None,
                "branch": p.branch.name if p.branch else "—",
                "designation": p.designation or "—", "phone": p.phone or "—",
                "join": nepdate.bs_str(p.join_date) if p.join_date else "—"}
    rows = [row(p) for p in base.filter(user__is_active=True).order_by("branch__name", "user__username")]
    dormant = [row(p) for p in base.filter(user__is_active=False).order_by("user__username")]
    return render(request, "clock/reports/employees.html", {"rows": rows, "dormant": dormant})


@staff_required
def summary(request):
    """Daily table: one row per worker per day, newest first."""
    since = timezone.localdate() - timedelta(days=SUMMARY_DAYS)
    groups = defaultdict(list)
    for p in Punch.objects.filter(at__date__gte=since).select_related("user", "branch"):
        groups[(timezone.localtime(p.at).date(), p.user.username)].append(p)
    rows = []
    for (d, u), plist in sorted(groups.items(), reverse=True):
        s = day_summary(plist)
        by, bm = nepdate.bs_year_month(d)
        diff, diff_cls = fmt_diff(s["total_min"])
        rows.append({
            "date_bs": nepdate.bs_str(d), "y": by, "m": bm,
            "diff": diff, "diff_cls": diff_cls,
            "worker": u, "worker_id": plist[0].user_id,
            "branch": ", ".join(sorted({x.branch.name for x in plist if x.branch})) or "-",
            "worked": fmt_min(s["worked_min"]),
            "total": fmt_min(s["total_min"]),
            "flagged": any(x.flagged for x in plist),
            "open": s["open"],
            "missed_out": s["missed_out"],
        })
    return render(request, "clock/reports/summary.html", {"rows": rows,
        "duty": settings.DUTY_MINUTES // 60})


@staff_required
def monthly(request):
    """Monthly table: one row per worker, whole month rolled up."""
    y, m = month_params(request)
    start, end = nepdate.month_range_ad(y, m)
    month_days = (end - start).days
    by_user = defaultdict(list)
    for p in Punch.objects.filter(at__date__gte=start, at__date__lt=end).select_related(
            "user__profile", "branch"):
        by_user[p.user].append(p)

    rows = []
    for user in sorted(by_user, key=lambda u: u.username):
        prof = getattr(user, "profile", None)
        t = month_totals(group_by_day(by_user[user]))
        rows.append({
            "code": (prof.emp_code if prof and prof.emp_code else "—"),
            "worker": prof.name if prof else user.username, "worker_id": user.id,
            "branch": ", ".join(sorted(t["branches"])) or "-",
            "days": t["days"],
            "worked": fmt_min(t["worked"]), "total": fmt_min(t["total"]),
            "overtime": fmt_min(t["ot"]), "under": fmt_min(t["under"]),
            "flagged_days": t["flagged_days"], "missed": t["missed"],
        })

    ctx = {"rows": rows, "duty": settings.DUTY_MINUTES // 60, "month_days": month_days}
    ctx.update(month_nav(y, m))
    return render(request, "clock/reports/monthly.html", ctx)


@staff_required
def branches(request):
    """Level 1 of the drill-down: a card per branch, tap to open it."""
    today = timezone.localdate()
    # 3 queries total regardless of branch/staff count
    staff_by_branch = defaultdict(list)
    for branch_id, user_id in WorkerProfile.objects.filter(
            user__is_active=True, user__is_staff=False).values_list("branch_id", "user_id"):
        staff_by_branch[branch_id].append(user_id)
    last_kind = {}   # user_id -> kind of their last punch today (query is at-ordered)
    for user_id, kind in Punch.objects.filter(at__date=today).values_list("user_id", "kind"):
        last_kind[user_id] = kind
    rows = [{
        "b": b,
        "staff": len(staff_by_branch.get(b.id, [])),
        "on_duty": sum(1 for uid in staff_by_branch.get(b.id, []) if last_kind.get(uid) == "IN"),
    } for b in Branch.objects.order_by("name")]
    return render(request, "clock/reports/branches.html", {"rows": rows})


@staff_required
def branch_detail(request, bid):
    """Level 2: this branch's staff — live status + their month so far."""
    branch = get_object_or_404(Branch, pk=bid)
    y, m = month_params(request)
    start, end = nepdate.month_range_ad(y, m)
    today = timezone.localdate()
    profiles = list(branch.workerprofile_set.filter(user__is_active=True, user__is_staff=False)
                    .select_related("user").order_by("user__username"))
    uids = [p.user_id for p in profiles]
    # 2 bulk queries instead of 2 per worker
    today_by_user = defaultdict(list)
    for p in Punch.objects.filter(user_id__in=uids, at__date=today):
        today_by_user[p.user_id].append(p)
    month_by_user = defaultdict(list)
    for p in Punch.objects.filter(user_id__in=uids, at__date__gte=start,
                                  at__date__lt=end).select_related("branch"):
        month_by_user[p.user_id].append(p)

    rows = []
    for prof in profiles:
        u = prof.user
        tp = today_by_user.get(u.id, [])
        ts = day_summary(tp)
        t = month_totals(group_by_day(month_by_user.get(u.id, [])))
        rows.append({
            "user": u, "name": prof.name,
            "status": "absent" if not tp else ("on duty" if ts["open"] else "done"),
            "today": fmt_min(ts["total_min"]) if tp else "—",
            "days": t["days"], "total": fmt_min(t["total"]),
            "overtime": fmt_min(t["ot"]), "under": fmt_min(t["under"]),
            "flagged_days": t["flagged_days"], "missed": t["missed"],
        })
    ctx = {"branch": branch, "rows": rows}
    ctx.update(month_nav(y, m))
    return render(request, "clock/reports/branch.html", ctx)


@staff_required
def worker_month(request, uid):
    """Level 3: one worker's month — every day's in→out pairs + totals."""
    worker = get_object_or_404(User, pk=uid)
    prof = getattr(worker, "profile", None)
    y, m = month_params(request)
    start, end = nepdate.month_range_ad(y, m)

    days = group_by_day(worker.punches.filter(at__date__gte=start, at__date__lt=end).select_related("branch"))
    rows = []
    for d in sorted(days, reverse=True):
        plist = days[d]
        s = day_summary(plist)
        diff, diff_cls = fmt_diff(s["total_min"])
        by, bm, bd = nepdate.to_bs_parts(d)
        rows.append({
            "diff": diff, "diff_cls": diff_cls, "by": by, "bm": bm, "bd": bd,
            "date_bs": f'{d.strftime("%a")} {nepdate.bs_day_month(d)}',
            "branch": ", ".join(sorted({x.branch.name for x in plist if x.branch})) or "-",
            "blocks": day_blocks(plist),
            "worked": fmt_min(s["worked_min"]), "total": fmt_min(s["total_min"]),
            "flagged": any(x.flagged for x in plist),
            "open": s["open"], "missed_out": s["missed_out"],
        })

    join_parts = nepdate.to_bs_parts(prof.join_date) if prof and prof.join_date else None
    t = month_totals(days)
    ctx = {
        "worker": worker, "prof": prof, "display_name": prof.name if prof else worker.username,
        "branch": prof.branch if prof else None, "rows": rows,
        "duty": settings.DUTY_MINUTES // 60,
        "join_parts": join_parts,
        "t_days": t["days"], "t_worked": fmt_min(t["worked"]), "t_total": fmt_min(t["total"]),
        "t_ot": fmt_min(t["ot"]), "t_under": fmt_min(t["under"]),
        "t_under_days": t["under_days"], "t_flagged": t["flagged_days"], "t_missed": t["missed"],
    }
    ctx.update(month_nav(y, m))
    return render(request, "clock/reports/worker.html", ctx)

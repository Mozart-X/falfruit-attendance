"""Head-office pages. All staff-only (workers get 403).

The drill-down: branches -> branch staff -> one worker's month sheet.
Plus two flat tables: daily (all workers x days) and monthly (all
workers rolled up). No pay math here — that's clock/hours.py.
"""
from collections import defaultdict
from datetime import timedelta

from django.contrib.auth.models import User
from django.shortcuts import render, get_object_or_404
from django.utils import timezone

from .. import nepdate
from ..hours import (day_summary, day_blocks, day_moved, duty_minutes, fmt_min,
                     fmt_diff, group_by_day, month_totals)
from ..models import Punch, Branch, WorkerProfile, AttendanceRequest, SiteSettings
from ._common import staff_required, month_params, month_nav


@staff_required
def dashboard(request):
    """Landing page: today's staff status at a glance + stat tiles."""
    today = timezone.localdate()
    cfg = SiteSettings.load()
    profiles = list(WorkerProfile.objects.filter(user__is_active=True, user__is_staff=False)
                    .select_related("user", "branch").order_by("branch__name", "user__username"))
    punches_today = defaultdict(list)
    for p in Punch.objects.filter(at__date=today):
        punches_today[p.user_id].append(p)

    rows = []
    n_duty = n_done = n_absent = 0
    for prof in profiles:
        plist = punches_today.get(prof.user_id, [])
        s = day_summary(plist, cfg)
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
    """Daily table: one row per worker per day, newest first — ONE BS month.

    It used to show a rolling 62 days, which always ran off the end of the
    month: the Bhadra table trailed into Shrawan with no divider, so reading a
    single month meant scrolling past a few hundred rows of the previous one.
    Scoped to a BS month with the same ‹ prev / next › bar as the Monthly page,
    so the two reports now agree on what a month is.
    """
    cfg = SiteSettings.load()
    y, m = month_params(request)
    start, end = nepdate.month_range_ad(y, m)
    groups = defaultdict(list)
    # Key on user_id, not on the displayed name: two workers who share a name
    # (common here — "Ram Bahadur" twice) used to merge into ONE row, so one of
    # them vanished from the day and the other showed a doubled shift. A deleted
    # account has user_id=None, so those fall back to the frozen name to stay
    # apart from each other, and dereferencing p.user is avoided either way.
    for p in Punch.objects.filter(at__date__gte=start, at__date__lt=end).select_related(
            "user__profile", "branch"):
        key = (timezone.localtime(p.at).date(),
               p.user_id or 0, p.worker_name if p.user_id is None else "")
        groups[key].append(p)
    rows = []
    # newest day first, then by name within the day — keying on the id above
    # would otherwise have ordered each day by user id, which reads as random
    def order(item):
        (d, _uid, _frozen), plist = item
        return (-d.toordinal(), plist[0].display_name.lower())

    for (d, _uid, _frozen), plist in sorted(groups.items(), key=order):
        s = day_summary(plist, cfg)
        by, bm = nepdate.bs_year_month(d)
        diff, diff_cls = fmt_diff(s["total_min"], cfg)
        rows.append({
            "date_bs": nepdate.bs_str(d), "y": by, "m": bm,
            "diff": diff, "diff_cls": diff_cls,
            "worker": plist[0].display_name, "worker_id": plist[0].user_id,
            "branch": ", ".join(sorted({x.branch.name for x in plist if x.branch})) or "-",
            "moved": day_moved(plist),
            "worked": fmt_min(s["worked_min"]),
            "total": fmt_min(s["total_min"]),
            "flagged": any(x.flagged for x in plist),
            "open": s["open"],
            "missed_out": s["missed_out"],
        })
    ctx = {"rows": rows, "duty": duty_minutes(cfg) // 60,
           "month_days": (end - start).days}
    ctx.update(month_nav(y, m))
    return render(request, "clock/reports/summary.html", ctx)


@staff_required
def monthly(request):
    """Monthly table: one row per worker, whole month rolled up."""
    y, m = month_params(request)
    start, end = nepdate.month_range_ad(y, m)
    month_days = (end - start).days
    cfg = SiteSettings.load()
    # key on user_id (None for deleted accounts) rather than the User object, so
    # a deleted worker's month still appears instead of crashing the page
    by_user = defaultdict(list)
    for p in Punch.objects.filter(at__date__gte=start, at__date__lt=end).select_related(
            "user__profile", "branch"):
        by_user[p.user_id].append(p)

    rows = []
    def sort_key(uid):
        first = by_user[uid][0]
        return (uid is None, first.display_name.lower())

    for uid in sorted(by_user, key=sort_key):
        plist = by_user[uid]
        user = plist[0].user                      # None once the account is gone
        prof = getattr(user, "profile", None) if user else None
        t = month_totals(group_by_day(plist), cfg)
        rows.append({
            "code": (prof.emp_code if prof and prof.emp_code else plist[0].worker_code or "—"),
            "worker": plist[0].display_name, "worker_id": uid,
            "branch": ", ".join(sorted(t["branches"])) or "-",
            "days": t["days"],
            "worked": fmt_min(t["worked"]), "total": fmt_min(t["total"]),
            "overtime": fmt_min(t["ot"]), "under": fmt_min(t["under"]),
            "flagged_days": t["flagged_days"], "missed": t["missed"],
            "moved_days": t["moved_days"],
        })

    ctx = {"rows": rows, "duty": duty_minutes(cfg) // 60, "month_days": month_days}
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
    cfg = SiteSettings.load()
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
        ts = day_summary(tp, cfg)
        t = month_totals(group_by_day(month_by_user.get(u.id, [])), cfg)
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
    cfg = SiteSettings.load()

    days = group_by_day(worker.punches.filter(at__date__gte=start, at__date__lt=end).select_related("branch"))

    # Every day of the month gets a row, not just the days with punches. A day
    # with no check-in used to produce no row at all, so it was invisible: you
    # could only spot it by noticing a date missing from the list. It now reads
    # "duty off / absent", which is as far as the app can honestly go — the duty
    # roster lives outside the system, so nothing here can tell a rostered day
    # off from a no-show. Head office reads it against the roster.
    #
    # Display only. These rows are NOT fed into month_totals, so "present days"
    # and the hour totals below the table are unchanged.
    today = timezone.localdate()
    last = min(end - timedelta(days=1), today)      # never mark future days absent
    join = prof.join_date if prof else None

    rows = []
    d = last
    while d >= start:
        if d < (join or start):                     # before they joined: not their day
            break
        plist = days.get(d)
        by, bm, bd = nepdate.to_bs_parts(d)
        base = {"by": by, "bm": bm, "bd": bd,
                "date_bs": f'{d.strftime("%a")} {nepdate.bs_day_month(d)}'}
        if not plist:
            rows.append({**base, "off": True, "branch": "—", "blocks": [],
                         "total": "—", "diff": "", "diff_cls": "", "moved": False,
                         "worked": "—", "flagged": False, "open": False,
                         "missed_out": False})
            d -= timedelta(days=1)
            continue
        s = day_summary(plist, cfg)
        diff, diff_cls = fmt_diff(s["total_min"], cfg)
        rows.append({
            **base, "off": False,
            "diff": diff, "diff_cls": diff_cls,
            "branch": ", ".join(sorted({x.branch.name for x in plist if x.branch})) or "-",
            "moved": day_moved(plist),
            "blocks": day_blocks(plist),
            "worked": fmt_min(s["worked_min"]), "total": fmt_min(s["total_min"]),
            "flagged": any(x.flagged for x in plist),
            "open": s["open"], "missed_out": s["missed_out"],
        })
        d -= timedelta(days=1)

    join_parts = nepdate.to_bs_parts(prof.join_date) if prof and prof.join_date else None
    t = month_totals(days, cfg)
    ctx = {
        "worker": worker, "prof": prof, "display_name": prof.name if prof else worker.username,
        "branch": prof.branch if prof else None, "rows": rows,
        "duty": duty_minutes(cfg) // 60,
        "join_parts": join_parts,
        "t_days": t["days"], "t_worked": fmt_min(t["worked"]), "t_total": fmt_min(t["total"]),
        "t_ot": fmt_min(t["ot"]), "t_under": fmt_min(t["under"]),
        "t_under_days": t["under_days"], "t_flagged": t["flagged_days"], "t_missed": t["missed"],
        "t_moved": t["moved_days"],
    }
    ctx.update(month_nav(y, m))
    return render(request, "clock/reports/worker.html", ctx)

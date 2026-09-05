"""Excel export for salary: one BS month, scoped to a worker, a branch,
or every branch.

Workbook layout:
- "Summary"      one row per worker: days, hours (text + number), OT,
                 undertime, issue counts. The number columns are plain
                 decimals so salary = hours * rate works in Excel.
- "Daily detail" one row per worker per day with the in->out punches.
"""
import re
from collections import defaultdict
from io import BytesIO

from django.contrib.auth.models import User
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from .. import nepdate
from ..hours import day_summary, day_blocks, fmt_min, fmt_diff, group_by_day, month_totals
from ..models import Punch, Branch, SiteSettings
from ._common import staff_required, month_params


def _int_or_404(v):
    """?worker=abc used to reach the ORM and 500 with a ValueError. A junk id is
    a missing record, not a server fault."""
    try:
        return int(v)
    except (TypeError, ValueError):
        raise Http404("No such record.")


def _hours_num(minutes):
    return round(minutes / 60.0, 2)


def _issues(flagged_days, missed):
    parts = []
    if flagged_days: parts.append(f"flagged {flagged_days}")
    if missed: parts.append(f"no-OUT {missed}")
    return ", ".join(parts)


@staff_required
def export_xlsx(request):
    y, m = month_params(request)
    start, end = nepdate.month_range_ad(y, m)
    qs = Punch.objects.filter(at__date__gte=start, at__date__lt=end).select_related("user", "branch")

    scope = "all-branches"
    if request.GET.get("worker"):
        u = get_object_or_404(User, pk=_int_or_404(request.GET["worker"]))
        qs = qs.filter(user=u)
        scope = u.username
    elif request.GET.get("branch"):
        b = get_object_or_404(Branch, pk=_int_or_404(request.GET["branch"]))
        qs = qs.filter(user__profile__branch=b)
        scope = b.name

    # Key on user_id, never on the User object: a deleted account leaves
    # user=None on its punches, and every such row collapsing into one None key
    # used to blow the whole export up on `u.username`. Deleted workers are kept
    # apart by the name frozen onto each punch.
    by_user = defaultdict(list)
    for p in qs.select_related("user__profile"):
        by_user[(p.user_id, p.worker_name if p.user_id is None else "")].append(p)

    wb = Workbook()
    bold = Font(bold=True)

    ws = wb.active
    ws.title = "Summary"
    ws.append([f"Attendance — {nepdate.month_name(m)} {y}", "", f"scope: {scope}"])
    ws["A1"].font = bold
    ws.append([])
    head = ["Emp code", "Worker", "Branch", "Present days", "Hours", "Hours (number)",
             "Overtime", "OT (number)", "Undertime", "Under (number)", "Issues"]
    ws.append(head)
    for c in range(1, len(head) + 1):
        ws.cell(row=3, column=c).font = bold

    detail_rows = []
    # one settings read for the whole workbook instead of one per day per worker
    cfg = SiteSettings.load()

    def sort_key(key):
        first = by_user[key][0]
        return (key[0] is None, first.display_name.lower())

    for key in sorted(by_user, key=sort_key):
        punches = by_user[key]
        user = punches[0].user                     # None once the account is gone
        prof = getattr(user, "profile", None) if user else None
        name = punches[0].display_name
        code = (prof.emp_code if prof and prof.emp_code else punches[0].worker_code or "")
        days = group_by_day(punches)
        t = month_totals(days, cfg)
        ws.append([
            code, name, ", ".join(sorted(t["branches"])) or "-", t["days"],
            fmt_min(t["total"]), _hours_num(t["total"]),
            fmt_min(t["ot"]), _hours_num(t["ot"]),
            fmt_min(t["under"]), _hours_num(t["under"]),
            _issues(t["flagged_days"], t["missed"]),
        ])
        for d in sorted(days):
            plist = days[d]
            s = day_summary(plist, cfg)
            diff, _cls = fmt_diff(s["total_min"], cfg)
            issues = []
            if any(x.flagged for x in plist): issues.append("flagged")
            if s["missed_out"]: issues.append("no-OUT")
            detail_rows.append([
                name, nepdate.bs_str(d), d.strftime("%A"),
                ", ".join(sorted({x.branch.name for x in plist if x.branch})) or "-",
                "  ·  ".join(day_blocks(plist)),
                fmt_min(s["total_min"]), _hours_num(s["total_min"]),
                diff, ", ".join(issues),
            ])

    ws2 = wb.create_sheet("Daily detail")
    head2 = ["Worker", "Date (BS)", "Weekday", "Branch", "Check in → out",
             "Hours", "Hours (number)", "Over / Short", "Issues"]
    ws2.append(head2)
    for c in range(1, len(head2) + 1):
        ws2.cell(row=1, column=c).font = bold
    for row in detail_rows:
        ws2.append(row)

    for sheet, widths in ((ws, (14, 20, 6, 10, 14, 10, 12, 10, 14, 18)),
                          (ws2, (14, 16, 11, 18, 40, 10, 14, 12, 16))):
        for i, w in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(i)].width = w

    buf = BytesIO()
    wb.save(buf)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    safe_scope = re.sub(r'[^A-Za-z0-9._-]+', "-", scope).strip("-") or "export"
    resp["Content-Disposition"] = (
        f'attachment; filename="attendance-{y}-{nepdate.month_name(m)}-{safe_scope}.xlsx"')
    return resp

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
from openpyxl.styles import Alignment, Font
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


# Roughly what Excel does when you double-click a column border, which is what
# people did to every sheet before opening it. The widths used to be a hand-
# written tuple, and it had drifted badly: Branch was 6 characters wide while
# holding "Falfruit Balkot, Falfruit Bansbari, Falfruit Bhimsengola, Falfruit
# Kanibahal", and the Summary tuple had 10 entries for 11 columns, so Issues
# got no width at all. Measuring the actual content cannot drift.
AUTOFIT_MIN, AUTOFIT_MAX = 9, 60


def _autofit(ws, from_row=1):
    """Size every column to its longest cell, within sane bounds.

    Starts below any title row: the Summary sheet's A1 holds a long banner that
    would otherwise stretch the first column across the screen.
    """
    for col in range(1, ws.max_column + 1):
        longest = 0
        for row in range(from_row, ws.max_row + 1):
            v = ws.cell(row=row, column=col).value
            if v is None:
                continue
            # a cell can hold several lines; the widest one decides
            longest = max(longest, max(len(part) for part in str(v).split("\n")))
        # +3 leaves room for the filter arrow the header row now carries
        width = min(AUTOFIT_MAX, max(AUTOFIT_MIN, longest + 3))
        ws.column_dimensions[get_column_letter(col)].width = width


CENTER = Alignment(horizontal="center", vertical="center")
LEFT = Alignment(horizontal="left", vertical="center")


def _align(ws, header_row, left_cols):
    """Centre every cell except the columns named in `left_cols`.

    Numbers and short counts read better centred, which is how these sheets get
    formatted by hand every month. Names, branch lists and the in/out blocks
    stay left — they are long and ragged, and centring them makes each row start
    in a different place, which is harder to scan down, not easier.
    """
    for row in range(header_row, ws.max_row + 1):
        for col in range(1, ws.max_column + 1):
            ws.cell(row=row, column=col).alignment = (
                LEFT if col in left_cols else CENTER)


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
    # Phone, not "Emp code", is the identifier here. Nobody ever filled emp_code
    # in, so it was a blank column on every payroll sheet, whereas a phone number
    # is already known, unique per person, and one they can recite. It is what
    # tells two staff with the same name apart on a payslip.
    # Blank for a deleted account: the phone lives on the profile, and unlike the
    # name it is not frozen onto the punch, so it goes when the account does.
    head = ["Worker", "Phone", "Branch", "Present days", "Hours", "Hours (number)",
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
        phone = (prof.phone if prof else "") or ""
        days = group_by_day(punches)
        t = month_totals(days, cfg)
        ws.append([
            name, phone, ", ".join(sorted(t["branches"])) or "-", t["days"],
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

    # Summary: freeze under the header row so the column names stay put, and
    # give the header a filter so payroll can sort by hours without selecting
    # anything first.
    ws.freeze_panes = "A4"
    ws.auto_filter.ref = f"A3:{get_column_letter(len(head))}{max(ws.max_row, 4)}"
    # 1 Worker, 3 Branch stay left: long, ragged text
    _align(ws, header_row=3, left_cols={1, 3})
    _autofit(ws, from_row=3)

    ws2.freeze_panes = "A2"
    ws2.auto_filter.ref = f"A1:{get_column_letter(len(head2))}{max(ws2.max_row, 2)}"
    # 1 Worker, 4 Branch, 5 Check in -> out stay left
    _align(ws2, header_row=1, left_cols={1, 4, 5})
    _autofit(ws2, from_row=1)

    buf = BytesIO()
    wb.save(buf)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    safe_scope = re.sub(r'[^A-Za-z0-9._-]+', "-", scope).strip("-") or "export"
    resp["Content-Disposition"] = (
        f'attachment; filename="attendance-{y}-{nepdate.month_name(m)}-{safe_scope}.xlsx"')
    return resp

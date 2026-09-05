"""Head-office management: staff add/remove, employee (PIS) edit, branch
setup, and the shared "write a manual day" helper.

Removing a worker never deletes data — the account is deactivated so they
can't log in, but every punch stays for payroll history. Manually written
punches are stored unflagged (head office vouched for them).
"""
from datetime import datetime

from django.contrib.auth.models import User
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from .. import nepdate
from ..audit import record
from ..models import Branch, WorkerProfile, Punch
from ._common import staff_required, post_bs_date


def _field(request, name, model, field, default=""):
    """One POSTed text field, trimmed to what the column can actually hold.

    SQLite does not enforce max_length, so an over-long name was stored intact
    here and would only blow up on a real database — or silently corrupt an
    export. Trim to the model's own limit rather than a number repeated by hand.
    """
    value = (request.POST.get(name) or default).strip()
    return value[:model._meta.get_field(field).max_length]


def phone_taken_by(phone, exclude_user_id=None):
    """The other employee already using this phone number, or None.

    Phone is the identifier payroll reads, so two people sharing one makes it
    useless for exactly the case it exists to solve: telling apart two staff
    with the same name. Checked here rather than as a unique column on the
    model — a database constraint would treat every blank as a duplicate of
    every other blank, and most staff have no number on file yet.
    """
    phone = (phone or "").strip()
    if not phone:
        return None                       # blank is always allowed
    qs = WorkerProfile.objects.filter(phone=phone).select_related("user")
    if exclude_user_id is not None:
        qs = qs.exclude(user_id=exclude_user_id)
    return qs.first()


def _branch_from_post(value):
    """A branch id from a form field, or None.

    `.filter(pk="abc")` raises ValueError rather than matching nothing, so a
    hand-edited form used to 500 the page instead of just leaving the branch
    unset.
    """
    try:
        return Branch.objects.filter(pk=int(value)).first()
    except (TypeError, ValueError):
        return None


def _wback(uid, d=None, **msg):
    """Back to the worker sheet, landing on the BS month of the edited day."""
    if d is not None:
        by, bm = nepdate.bs_year_month(d)
        msg.update(y=by, m=bm)
    return redirect(f"/clock/worker/{uid}/?{urlencode(msg)}")


def day_branch(worker, d, fallback=None):
    """Which branch a given day was actually worked at.

    Matters for regular staff, who may punch anywhere: a manual entry must not
    be filed against their home branch just because that is what their profile
    says. Falls back to the passed branch, then the home branch.
    """
    existing = worker.punches.filter(at__date=d).exclude(branch=None).order_by("at").first()
    if existing:
        return existing.branch
    if fallback:
        return fallback
    prof = getattr(worker, "profile", None)
    return prof.branch if prof else None


def apply_manual_day(worker, d, in_s, out_s, commit=True, branch=None):
    """Validate, and optionally write, IN/OUT punches for one day.

    Returns (ok, message). ONE rule set, used by three callers: the admin
    fix-form, attendance-request approval, and the worker's request form
    (with commit=False). Validating in only one of those is how a worker
    used to file a request that approval could never accept.

    `branch` says where the day was worked. Left blank it is inferred from the
    day's existing punches, then the worker's home branch — never blindly the
    home branch, which would misfile every manual day for roving staff.
    """
    if d > timezone.localdate():
        return False, "That day is in the future."

    def at(hhmm):
        return timezone.make_aware(datetime.combine(d, datetime.strptime(hhmm, "%H:%M").time()))

    try:
        t_in = at(in_s) if in_s else None
        t_out = at(out_s) if out_s else None
    except ValueError:
        return False, "Times must look like 14:30."
    if not t_in and not t_out:
        return False, "Enter a check-in time, a check-out time, or both."
    if t_in and t_out and t_out <= t_in:
        return False, "Check-out must be later than check-in."

    day = list(worker.punches.filter(at__date=d).order_by("at"))
    is_open = bool(day) and day[-1].kind == "IN"
    if t_in and is_open:
        open_at = timezone.localtime(day[-1].at).strftime("%I:%M %p").lstrip("0")
        return False, (f"That day already has a check-in at {open_at} with no check-out. "
                       "Enter only a check-out time to close it.")
    if t_out and not t_in:
        if not is_open:
            return False, ("That day has no check-in on record, so a check-out on its own "
                           "can't be saved. Enter both a check-in and a check-out time.")
        if t_out <= day[-1].at:
            open_at = timezone.localtime(day[-1].at).strftime("%I:%M %p").lstrip("0")
            return False, f"Check-out must be later than the existing check-in at {open_at}."

    what = "Check-in + check-out" if (t_in and t_out) else ("Check-in" if t_in else "Check-out")
    if not commit:
        return True, f"{what} can be recorded for {nepdate.bs_str(d)}."

    at_branch = day_branch(worker, d, fallback=branch)
    with transaction.atomic():
        if t_in:
            Punch.objects.create(user=worker, branch=at_branch, kind="IN", at=t_in, flagged=False)
        if t_out:
            Punch.objects.create(user=worker, branch=at_branch, kind="OUT", at=t_out, flagged=False)
    where = f" at {at_branch.name}" if at_branch else ""
    return True, f"{what} saved for {nepdate.bs_str(d)}{where}."


def _dayback(uid, d, **msg):
    by, bm, bd = nepdate.to_bs_parts(d)
    return redirect(f"/clock/worker/{uid}/day/?{urlencode({'y': by, 'm': bm, 'd': bd, **msg})}")


def _day_pairs(punches):
    """Ordered punches -> list of {in, out} session pairs (times as 'HH:MM').
    An unclosed check-in gets a blank check-out; a stray check-out gets a blank in."""
    pairs = []; open_in = None
    for p in sorted(punches, key=lambda x: x.at):
        t = timezone.localtime(p.at).strftime("%H:%M")
        if p.kind == "IN":
            if open_in is not None:
                pairs.append({"in": open_in, "out": ""})
            open_in = t
        else:
            if open_in is not None:
                pairs.append({"in": open_in, "out": t}); open_in = None
            else:
                pairs.append({"in": "", "out": t})
    if open_in is not None:
        pairs.append({"in": open_in, "out": ""})
    return pairs


@staff_required
def worker_day(request, uid):
    """Editor for ONE day as In->Out session pairs. Add pairs, change times,
    leave a check-out blank (forgot / failed), delete — save replaces the day."""
    worker = get_object_or_404(User, pk=uid)
    d = nepdate.parse_bs(request.GET.get("y"), request.GET.get("m"), request.GET.get("d"))
    if d is None:
        d = timezone.localdate()
    by, bm, bd = nepdate.to_bs_parts(d)
    prof = getattr(worker, "profile", None)
    return render(request, "clock/reports/day_edit.html", {
        "worker": worker, "display_name": prof.name if prof else worker.username,
        "pairs": _day_pairs(worker.punches.filter(at__date=d)),
        "date_bs": nepdate.bs_str(d), "by": by, "bm": bm, "bd": bd,
        "is_future": d > timezone.localdate(),
    })


@staff_required
@require_POST
def worker_day_save(request, uid):
    """Replace one day's punches from the submitted In/Out pairs."""
    worker = get_object_or_404(User, pk=uid)
    d = post_bs_date(request)
    if d is None:
        return _wback(uid, err="Pick a valid date.")
    if d > timezone.localdate():
        return _dayback(uid, d, err="Can't record a future day.")

    def parse(t):
        t = (t or "").strip()
        if not t:
            return None
        return datetime.strptime(t, "%H:%M").time()   # ValueError caught below

    entries = []
    try:
        for ti, to in zip(request.POST.getlist("time_in"), request.POST.getlist("time_out"), strict=False):
            tin, tout = parse(ti), parse(to)
            if tin and tout and tout <= tin:
                return _dayback(uid, d, err="A check-out must be after its check-in.")
            if tin:
                entries.append(("IN", tin))
            if tout:
                entries.append(("OUT", tout))
    except ValueError:
        return _dayback(uid, d, err="Times must look like 2:30 PM.")
    entries.sort(key=lambda e: e[1])

    # Read the day's real branches BEFORE deleting, so correcting a time doesn't
    # silently relocate the day. Taking ONE branch for the whole day was still
    # wrong for a shift that moved: a worker who opened at Home and closed at
    # Other had both halves rewritten to Home the first time anyone fixed a
    # typo, and the move disappeared from the reports. Keep each punch's own
    # branch, matched by position in the day, and fall back to the day's branch
    # for any row the editor added.
    existing = list(worker.punches.filter(at__date=d).order_by("at"))
    fallback = day_branch(worker, d)
    with transaction.atomic():
        worker.punches.filter(at__date=d).delete()
        for i, (kind, tt) in enumerate(entries):
            at = timezone.make_aware(datetime.combine(d, tt))
            was = existing[i].branch if i < len(existing) else None
            Punch.objects.create(user=worker, branch=was or fallback,
                                 kind=kind, at=at, flagged=False)
    n = len(entries)
    return _wback(uid, d, ok=f"Saved {n} entr{'y' if n == 1 else 'ies'} for {nepdate.bs_str(d)}.")


@staff_required
@require_POST
def worker_edit(request, uid):
    """Edit an employee's PIS details."""
    worker = get_object_or_404(User, pk=uid)
    # a User without a profile (e.g. one made by createsuperuser) used to 500 here
    prof = getattr(worker, "profile", None)
    if prof is None:
        prof = WorkerProfile.objects.create(user=worker)
    phone = _field(request, "phone", WorkerProfile, "phone")
    clash = phone_taken_by(phone, exclude_user_id=worker.id)
    if clash:
        return _wback(uid, err=f"{phone} is already {clash.name}'s number. "
                               "Phone numbers identify staff on payroll, so two "
                               "people can't share one.")
    prof.full_name = _field(request, "full_name", WorkerProfile, "full_name")
    prof.emp_code = _field(request, "emp_code", WorkerProfile, "emp_code")
    prof.designation = _field(request, "designation", WorkerProfile, "designation")
    prof.phone = phone
    prof.join_date = post_bs_date(request, "join")   # None if left blank
    prof.save()
    return _wback(uid, ok="Employee details saved.")


@staff_required
@require_POST
def worker_reset_password(request, uid):
    """Set a new password for a worker (they can't self-reset — no email)."""
    worker = get_object_or_404(User, pk=uid)
    if worker.is_staff:
        return _wback(uid, err="Change head-office passwords in Django admin.")
    pw = request.POST.get("password") or ""
    if len(pw) < 6:
        return _wback(uid, err="New password must be at least 6 characters.")
    worker.set_password(pw)
    worker.save()
    return _wback(uid, ok=f"Password reset for {worker.username}.")


@staff_required
@require_POST
def branch_create(request):
    name = _field(request, "name", Branch, "name")
    if not name:
        return redirect(f"/clock/branches/?{urlencode({'err': 'Enter a branch name.'})}")
    if Branch.objects.filter(name__iexact=name).exists():
        return redirect(f"/clock/branches/?{urlencode({'err': f'{name} already exists.'})}")
    try:
        radius = int(request.POST.get("radius_m") or 80)
    except ValueError:
        radius = 80
    Branch.objects.create(name=name, radius_m=_clamp_radius(radius))
    return redirect(f"/clock/branches/?{urlencode({'ok': f'Branch {name} created. Set its location on-site or below.'})}")


def _bback(**msg):
    return redirect(f"/clock/branches/?{urlencode(msg)}")


# Below 20 m normal GPS drift locks people out; above RADIUS_MAX_M the "fence"
# stops fencing anything -- a 50 km radius covers every branch at once, so every
# punch lands on whichever one sorts nearest and the geofence is decoration.
# Widen this if a genuine site needs it.
RADIUS_MIN_M, RADIUS_MAX_M = 20, 5000


def _clamp_radius(metres):
    return max(RADIUS_MIN_M, min(RADIUS_MAX_M, metres))


@staff_required
@require_POST
def branch_edit(request, bid):
    branch = get_object_or_404(Branch, pk=bid)
    before = (branch.name, branch.lat, branch.lon, branch.radius_m)
    name = _field(request, "name", Branch, "name")
    if name:
        # Branch.name is unique, so renaming onto another branch raised
        # IntegrityError and returned a 500 page instead of saying what was wrong.
        if Branch.objects.filter(name__iexact=name).exclude(pk=branch.pk).exists():
            return _bback(err=f"Another branch is already called {name}.")
        branch.name = name
    # Coordinates decide who can check in, so an impossible one is a typo worth
    # refusing, not storing. lat=999 was accepted and left a fence nobody on
    # Earth could ever stand inside — the branch silently stopped working and
    # the only symptom was workers being told they were 13,000 km away.
    limits = {"lat": (-90.0, 90.0), "lon": (-180.0, 180.0)}
    for f in ("lat", "lon"):
        v = (request.POST.get(f) or "").strip()
        try:
            parsed = float(v) if v else None
        except ValueError:
            return _bback(err=f"{f} must be a number.")
        if parsed is not None:
            low, high = limits[f]
            if not (low <= parsed <= high):
                return _bback(err=f"{f} must be between {low:g} and {high:g}.")
        setattr(branch, f, parsed)
    try:
        branch.radius_m = _clamp_radius(int(request.POST.get("radius_m") or branch.radius_m))
    except ValueError:
        pass
    branch.save()
    after = (branch.name, branch.lat, branch.lon, branch.radius_m)
    if after != before:
        record(request.user, branch,
               f"edited on Branches page: name/lat/lon/radius {before} -> {after}")
    return _bback(ok=f"Saved {branch.name}.")


@staff_required
@require_POST
def branch_delete(request, bid):
    branch = get_object_or_404(Branch, pk=bid)
    if Punch.objects.filter(branch=branch).exists():
        return _bback(err=f"Can't delete {branch.name} — it has attendance records.")
    if branch.workerprofile_set.filter(user__is_active=True).exists():
        return _bback(err=f"Move or remove {branch.name}'s staff first.")
    # branch staff granted this as an extra branch would silently lose the grant
    if branch.visiting_staff.filter(user__is_active=True).exists():
        n = branch.visiting_staff.filter(user__is_active=True).count()
        return _bback(err=f"{n} staff member{'s' if n != 1 else ''} can also check in at "
                          f"{branch.name}. Remove it from their extra branches first.")
    name = branch.name
    branch.delete()
    return _bback(ok=f"Branch {name} deleted.")


@staff_required
def create_staff(request):
    """Create-menu: add a worker, choosing staff type and home branch."""
    branches = Branch.objects.order_by("name")
    base = {"branches": branches, "staff_types": WorkerProfile.STAFF_TYPE}
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        ctx = {**base, "vals": request.POST}
        # ASCII only: isalnum() alone accepts other scripts' digits, which then
        # can't be typed reliably on a worker's phone keyboard
        if not (username.isascii() and username.isalnum()):
            ctx["err"] = "Username: English letters and numbers only."
        elif len(password) < 6:
            ctx["err"] = "Password must be at least 6 characters."
        elif User.objects.filter(username__iexact=username).exists():
            ctx["err"] = f"'{username}' is already taken."
        else:
            clash = phone_taken_by(request.POST.get("phone"))
            if clash:
                ctx["err"] = (f"{request.POST.get('phone').strip()} is already "
                              f"{clash.name}'s number. Phone numbers identify staff "
                              "on payroll, so two people can't share one.")
        if "err" in ctx:
            return render(request, "clock/reports/create_staff.html", ctx)

        staff_type = request.POST.get("staff_type")
        if staff_type not in dict(WorkerProfile.STAFF_TYPE):
            staff_type = WorkerProfile.REGULAR
        with transaction.atomic():
            u = User.objects.create_user(username=username, password=password)
            WorkerProfile.objects.create(
                user=u, branch=_branch_from_post(request.POST.get("branch")),
                staff_type=staff_type,
                full_name=_field(request, "full_name", WorkerProfile, "full_name"),
                designation=_field(request, "designation", WorkerProfile, "designation"),
                phone=_field(request, "phone", WorkerProfile, "phone"))
        return redirect(f"/clock/worker/{u.id}/?{urlencode({'ok': f'{username} created — they can sign in now.'})}")
    return render(request, "clock/reports/create_staff.html", base)


@staff_required
@require_POST
def staff_dormant(request, uid):
    """Move a worker to dormant: login off, dropped from active lists/branch,
    history kept. Reversible with 'bring back'."""
    worker = get_object_or_404(User, pk=uid)
    if worker.is_staff:
        return redirect(f"/clock/employees/?{urlencode({'err': 'Head-office accounts stay.'})}")
    worker.is_active = False
    worker.save(update_fields=["is_active"])
    return redirect(f"/clock/employees/?{urlencode({'ok': f'{worker.username} moved to dormant — history kept.'})}")


@staff_required
@require_POST
def staff_activate(request, uid):
    """Bring a dormant worker back to active."""
    worker = get_object_or_404(User, pk=uid)
    if worker.is_staff:
        # mirrors staff_dormant: head-office accounts are managed in Django admin
        return redirect(f"/clock/employees/?{urlencode({'err': 'Head-office accounts are managed in Django admin.'})}")
    worker.is_active = True
    worker.save(update_fields=["is_active"])
    return redirect(f"/clock/employees/?{urlencode({'ok': f'{worker.username} is active again.'})}")

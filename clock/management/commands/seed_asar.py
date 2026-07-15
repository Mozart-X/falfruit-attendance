"""Demo data: 6 staff + a month of Asar 2083 attendance.

Idempotent-ish: reruns won't duplicate users/branches; it clears and
regenerates each demo worker's Asar punches so numbers stay sensible.

    python manage.py seed_asar
"""
import random
from datetime import datetime, time, timedelta

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from clock import nepdate
from clock.models import Branch, WorkerProfile, Punch

BS_YEAR, ASAR = 2083, 3
PASSWORD = "worker123"

# (username, full name, emp code, designation, branch, lat, lon)
STAFF = [
    ("manisha", "Manisha Tamang",  "AI0003", "Sales Assistant", "Kathmandu"),
    ("bikash",  "Bikash Nepali",   "AI0004", "Sales Assistant", "Kathmandu"),
    ("sunil",   "Sunil Giri",      "AI0026", "Cashier",         "Kathmandu"),
    ("kriti",   "Kriti Bhatta",    "AI0029", "Sales Assistant", "Lalitpur"),
    ("purnima", "Purnima Sapkota", "AI0024", "Supervisor",      "Lalitpur"),
    ("sohan",   "Sohan Shrestha",  "AI0013", "Sales Assistant", "Duwakot"),
]
BRANCH_COORDS = {
    "Kathmandu": (27.7060, 85.3210, 80),
    "Lalitpur":  (27.6710, 85.3250, 80),
    "Duwakot":   (27.685004, 85.405372, 80),
}


class Command(BaseCommand):
    help = "Seed 6 demo staff with Asar 2083 attendance."

    def handle(self, *args, **opts):
        rng = random.Random(42)
        start, end = nepdate.month_range_ad(BS_YEAR, ASAR)
        today = timezone.localdate()
        last = min(end, today)   # don't create future/in-progress days

        branches = {}
        for name, (lat, lon, rad) in BRANCH_COORDS.items():
            b, _ = Branch.objects.get_or_create(
                name=name, defaults=dict(lat=lat, lon=lon, radius_m=rad))
            branches[name] = b

        made_punches = 0
        for uname, full, code, desig, bname in STAFF:
            u, created = User.objects.get_or_create(username=uname)
            if created:
                u.set_password(PASSWORD)
                u.save()
            WorkerProfile.objects.update_or_create(
                user=u, defaults=dict(branch=branches[bname], full_name=full,
                                      emp_code=code, designation=desig,
                                      join_date=start - timedelta(days=rng.randint(30, 400))))
            # regenerate this worker's Asar punches only
            u.punches.filter(at__date__gte=start, at__date__lt=end).delete()
            made_punches += self._month(u, branches[bname], start, last, rng)

        self.stdout.write(self.style.SUCCESS(
            f"Seeded {len(STAFF)} staff (password '{PASSWORD}'), "
            f"{made_punches} punches for {nepdate.month_name(ASAR)} {BS_YEAR}."))

    def _month(self, user, branch, start, last, rng):
        n = 0
        d = start
        while d < last:
            if d.weekday() != 5:           # Saturday off
                n += self._day(user, branch, d, rng)
            d += timedelta(days=1)
        return n

    def _day(self, user, branch, d, rng):
        r = rng.random()
        if r < 0.08:                       # absent
            return 0
        if r < 0.14:                       # forgot checkout (open session)
            sessions = [(self._t(9, rng, 25), None)]
        elif r < 0.30:                     # split shift with lunch break
            sessions = [(self._t(9, rng, 20), self._t(13, rng, 15)),
                        (self._t(14, rng, 15), self._t(18, rng, 40))]
        else:                              # normal single shift (+/- overtime)
            sessions = [(self._t(9, rng, 30), self._t(17, rng, 75))]
        made = 0
        for tin, tout in sessions:
            self._punch(user, branch, d, "IN", tin); made += 1
            if tout is not None:
                self._punch(user, branch, d, "OUT", tout); made += 1
        return made

    def _t(self, base_hour, rng, spread):
        mins = base_hour * 60 + rng.randint(-spread, spread)
        mins = max(0, min(23 * 60 + 59, mins))
        return time(mins // 60, mins % 60)

    def _punch(self, user, branch, d, kind, t):
        at = timezone.make_aware(datetime.combine(d, t))
        Punch.objects.create(user=user, branch=branch, kind=kind, at=at, flagged=False)

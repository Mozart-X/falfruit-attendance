"""Answer "why can't they check in?" and "who moved the branch?" in one place.

    python manage.py geofence_report

Shows each branch's stored coordinates (flagging any that look wrong or have a
too-tight radius), the most recent punches with the distances the app recorded,
and the admin change-log for branches.
"""
from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand
from django.utils import timezone

from clock.models import Branch, Punch


class Command(BaseCommand):
    help = "Geofence & branch-change diagnostic."

    def handle(self, *args, **opts):
        w = self.stdout.write

        w("\nBRANCHES (what the fence checks against)")
        for b in Branch.objects.order_by("id"):
            note = ""
            if b.lat is None or b.lon is None:
                note = "  <- NOT CALIBRATED (nobody can punch here)"
            elif not (26 < b.lat < 31 and 80 < b.lon < 89):
                note = "  <- COORDS OUTSIDE NEPAL (wrong / swapped)"
            elif b.radius_m < 40:
                note = f"  <- TIGHT RADIUS ({b.radius_m} m; GPS drift is 20-70 m)"
            w(f"  id={b.id}  {b.name!r:<26} lat={b.lat} lon={b.lon} r={b.radius_m}m{note}")

        w("\nLAST 15 PUNCHES (distance the app recorded when it accepted them)")
        for p in Punch.objects.select_related("branch").order_by("-at")[:15]:
            br = p.branch.name if p.branch else "-"
            d = f"{round(p.distance_m)}m" if p.distance_m is not None else "manual"
            acc = f"±{round(p.accuracy_m)}m" if p.accuracy_m is not None else "-"
            at = timezone.localtime(p.at).strftime("%m-%d %H:%M")
            w(f"  {at}  {p.display_name:<16} {p.kind:<3} @ {br:<20} dist={d:<7} acc={acc}")

        w("\nBRANCH CHANGE LOG (recalibrations and edits are now recorded here)")
        ct = ContentType.objects.get_for_model(Branch)
        rows = LogEntry.objects.filter(content_type=ct).select_related("user").order_by("-action_time")[:30]
        if not rows:
            w("  (no branch changes recorded yet — logging started this deploy)")
        for e in rows:
            t = timezone.localtime(e.action_time).strftime("%Y-%m-%d %H:%M")
            w(f"  {t}  {e.user.username:<12} {e.object_repr:<22} {e.change_message}")
        w("")

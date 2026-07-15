from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from clock.models import Branch, WorkerProfile

class Command(BaseCommand):
    help = "Create demo branches, workers, and an admin for the trial."
    def handle(self, *args, **opts):
        # branches near Kathmandu (edit later in admin or calibrate on-site)
        data = [("Baneshwor", 27.6890, 85.3450, 80),
                ("Lalitpur",  27.6710, 85.3250, 80)]
        branches = {}
        for name, lat, lon, rad in data:
            b, _ = Branch.objects.get_or_create(name=name, defaults=dict(lat=lat, lon=lon, radius_m=rad))
            branches[name] = b
        # head office (staff + can calibrate). login: admin / admin123
        # passwords are only set on first creation — re-running seed never resets them
        admin, created = User.objects.get_or_create(username="admin", defaults=dict(is_staff=True, is_superuser=True))
        admin.is_staff = True; admin.is_superuser = True
        if created: admin.set_password("admin123")
        admin.save()
        WorkerProfile.objects.get_or_create(user=admin, defaults=dict(branch=branches["Baneshwor"]))
        # workers. login: ram/ram12345 , sita/sita12345
        for uname, pw, br in [("ram","ram12345","Baneshwor"), ("sita","sita12345","Lalitpur")]:
            u, was_created = User.objects.get_or_create(username=uname)
            if was_created:
                u.set_password(pw); u.save()
            WorkerProfile.objects.get_or_create(user=u, defaults=dict(branch=branches[br]))
        self.stdout.write(self.style.SUCCESS(
            "Seeded. New-user logins: admin/admin123  ram/ram12345  sita/sita12345 "
            "(existing users and their passwords were left untouched)"))

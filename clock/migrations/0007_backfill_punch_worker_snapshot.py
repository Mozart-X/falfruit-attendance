"""Stamp worker_name/worker_code onto punches that predate those fields.

Without this, deleting a long-serving staff member would blank the name on
every punch they made before this upgrade — the exact data loss the snapshot
exists to prevent.
"""
from django.db import migrations


def fill_snapshot(apps, schema_editor):
    Punch = apps.get_model("clock", "Punch")
    WorkerProfile = apps.get_model("clock", "WorkerProfile")

    # one query for the lookup table, then one bulk write
    names = {}
    for prof in WorkerProfile.objects.select_related("user").all():
        names[prof.user_id] = (prof.full_name or prof.user.username, prof.emp_code or "")

    todo = []
    for p in Punch.objects.filter(worker_name="").exclude(user=None).select_related("user"):
        name, code = names.get(p.user_id, (p.user.username, ""))
        p.worker_name = name[:120]
        p.worker_code = code[:30]
        todo.append(p)
    if todo:
        Punch.objects.bulk_update(todo, ["worker_name", "worker_code"], batch_size=500)


def unfill(apps, schema_editor):
    """Reversible: the snapshot is derived data, so clearing it loses nothing
    while the accounts still exist."""
    apps.get_model("clock", "Punch").objects.update(worker_name="", worker_code="")


class Migration(migrations.Migration):
    dependencies = [("clock", "0006_sitesettings_punch_worker_code_punch_worker_name_and_more")]
    operations = [migrations.RunPython(fill_snapshot, unfill)]

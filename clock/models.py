from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone

class Branch(models.Model):
    name = models.CharField(max_length=80, unique=True)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    radius_m = models.PositiveIntegerField(default=80)
    def __str__(self): return self.name
    def calibrated(self): return self.lat is not None and self.lon is not None

def _photo_path(instance, filename):
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in ("jpg", "jpeg", "png", "webp"):
        ext = "jpg"
    return f"staff_photos/{instance.user_id}.{ext}"


class WorkerProfile(models.Model):
    """Employee master record (PIS). One per login account."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True)
    full_name = models.CharField(max_length=120, blank=True)
    emp_code = models.CharField(max_length=30, blank=True)
    designation = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    join_date = models.DateField(null=True, blank=True)
    # worker-editable, shown on their own punch page
    nickname = models.CharField(max_length=60, blank=True)
    photo = models.ImageField(upload_to=_photo_path, null=True, blank=True)
    # one-device binding: first device auto-binds; a different one needs approval
    device_id = models.CharField(max_length=64, blank=True)
    pending_device_id = models.CharField(max_length=64, blank=True)
    pending_device_at = models.DateTimeField(null=True, blank=True)
    def __str__(self): return f"{self.user.username} @ {self.branch}"
    @property
    def name(self):
        """Official name for head-office reports."""
        return self.full_name or self.user.username
    @property
    def punch_name(self):
        """What the worker sees on their own punch page."""
        return self.nickname or self.full_name or self.user.username


class AttendanceRequest(models.Model):
    """A worker asks head office to record a day they couldn't punch.
    On approval it becomes real IN/OUT punches; nothing is auto-trusted."""
    STATUS = [("P", "Pending"), ("A", "Approved"), ("R", "Rejected")]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="requests")
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True)
    date = models.DateField()
    time_in = models.TimeField(null=True, blank=True)
    time_out = models.TimeField(null=True, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=1, choices=STATUS, default="P")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    class Meta:
        ordering = ["-created_at"]
    def __str__(self):
        return f"{self.user} {self.date} [{self.get_status_display()}]"

class Punch(models.Model):
    KIND = [("IN", "Check In"), ("OUT", "Check Out")]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="punches")
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True)
    kind = models.CharField(max_length=3, choices=KIND)
    at = models.DateTimeField(default=timezone.now)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    distance_m = models.FloatField(null=True, blank=True)
    flagged = models.BooleanField(default=False)
    class Meta:
        ordering = ["at"]
        indexes = [
            models.Index(fields=["user", "at"]),   # per-worker day/month lookups
            models.Index(fields=["at"]),           # report date-range scans
        ]
    def __str__(self):
        return f"{self.user} {self.kind} {self.at:%Y-%m-%d %H:%M}{' (flagged)' if self.flagged else ''}"

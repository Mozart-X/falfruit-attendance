import re

from django.core.validators import (MaxValueValidator, MinValueValidator,
                                    RegexValidator)
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone

ACCENT_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _brand_ext(filename):
    ext = filename.rsplit(".", 1)[-1].lower()
    return ext if ext in ("png", "jpg", "jpeg", "webp", "svg") else "png"


# One stable filename per slot, so re-uploading replaces the old file instead
# of leaving orphans behind in media/branding/.
def brand_login_path(instance, filename):
    return f"branding/login_logo.{_brand_ext(filename)}"


def brand_admin_path(instance, filename):
    return f"branding/admin_logo.{_brand_ext(filename)}"


def brand_icon_path(instance, filename):
    return f"branding/app_icon.{_brand_ext(filename)}"


class SiteSettings(models.Model):
    """Everything head office can rebrand or retune without a deploy.

    Single row, id=1 — `SiteSettings.load()` is the only way to read it and
    is cached, so templates and the punch API can touch it per request.
    """
    company_name = models.CharField(
        max_length=80, default="Fal Fruit Nepal",
        help_text="Shown in the admin sidebar and on reports.")
    app_name = models.CharField(
        max_length=40, default="Attendance",
        help_text="Name under the icon when staff install the app on their phone.")
    support_note = models.CharField(
        max_length=120, blank=True,
        help_text="Optional line on the sign-in page, e.g. a phone number to call for help.")

    login_logo = models.ImageField(
        upload_to=brand_login_path, null=True, blank=True,
        help_text="Sign-in page. Wide logo, around 480×160 px, PNG with a transparent "
                  "background. It is scaled to fit — nothing is cropped.")
    admin_logo = models.ImageField(
        upload_to=brand_admin_path, null=True, blank=True,
        help_text="Admin sidebar and top bar. Square works best, around 128×128 px. "
                  "Falls back to your company initials if empty.")
    app_icon = models.ImageField(
        upload_to=brand_icon_path, null=True, blank=True,
        help_text="Home-screen icon when staff install the app. Must be square — "
                  "512×512 px PNG. Avoid transparency; Android fills it with your accent colour.")

    accent = models.CharField(
        max_length=7, default="#17a2b8",
        validators=[RegexValidator(
            r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$",
            "Use a hex colour like #17a2b8 (or the 3-digit short form, #1ab).")],
        help_text="Main colour for buttons and panel headers, as a hex code like #17a2b8.")

    # --- attendance policy (was hardcoded in settings.py) ---
    duty_minutes = models.PositiveIntegerField(
        default=480, validators=[MinValueValidator(60), MaxValueValidator(1440)],
        help_text="Minimum duty per day, in minutes. 480 = 8 hours.")
    punch_gap_sec = models.PositiveIntegerField(
        default=15, validators=[MaxValueValidator(600)],
        help_text="A second punch within this many seconds is refused, so a "
                  "double-tap can't open and close a shift.")
    reveal_ms = models.PositiveIntegerField(
        default=400, validators=[MaxValueValidator(5000)],
        help_text="How long the 'Checking in…' message shows before the result appears, "
                  "in milliseconds. 400 feels instant; 0 is bare-minimum feedback.")
    setup_credit_min = models.PositiveIntegerField(
        default=0, validators=[MaxValueValidator(240)],
        help_text="Extra paid minutes granted for each worked day. 0 = off.")
    gps_max_accuracy_m = models.PositiveIntegerField(
        default=150, validators=[MaxValueValidator(2000)],
        help_text="Refuse a punch when the phone says its own reading could be out by "
                  "more than this many metres. Normal indoor drift is 20-70 m, so 150 "
                  "only stops readings too vague to place anyone. 0 = accept any.")

    class Meta:
        verbose_name = "Site settings"
        verbose_name_plural = "Site settings"

    def __str__(self):
        return self.company_name

    def save(self, *args, **kwargs):
        self.pk = 1                       # single row, always
        # objects.create() passes force_insert=True, which would collide with the
        # existing row and raise IntegrityError. Downgrade it to an update so any
        # way of saving this model converges on the one row instead of blowing up.
        if kwargs.get("force_insert") and type(self).objects.filter(pk=1).exists():
            kwargs["force_insert"] = False
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):    # noqa: ARG002 - signature must match
        """Refuse deletion: every page reads this row."""
        return

    @classmethod
    def load(cls):
        """The singleton, created with defaults on first use.

        Deliberately NOT cached. An earlier version memoised this on the class,
        which was faster but held a stale object across a rolled-back
        transaction. Callers that read policy numbers inside a per-day loop pass
        the result down instead (see hours.py) — explicit beats a cache whose
        invalidation you have to reason about.
        """
        return cls.objects.get_or_create(pk=1)[0]

    @property
    def initials(self):
        parts = [w for w in self.company_name.split() if w]
        return "".join(w[0] for w in parts[:2]).upper() or "FF"

    @property
    def accent_css(self):
        """The accent, guaranteed safe to drop into a stylesheet.

        Templates interpolate this straight into a CSS custom property. The
        validator above stops a bad value being SAVED, but it only runs in admin
        forms, and a row written before the validator existed is still in the
        database — so the value is checked again at render. Anything that is not
        a plain hex colour falls back to the default instead of escaping the
        declaration and rewriting the rest of the page's CSS.
        """
        return self.accent if ACCENT_RE.match(self.accent or "") else "#17a2b8"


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
    REGULAR, BRANCH_ONLY = "R", "B"
    STAFF_TYPE = [
        (REGULAR, "Regular staff — may punch at any branch"),
        (BRANCH_ONLY, "Branch staff — home branch only"),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True,
                               verbose_name="home branch",
                               help_text="Where this person normally works. Punches made "
                                         "anywhere else are marked as away in reports.")
    staff_type = models.CharField(
        max_length=1, choices=STAFF_TYPE, default=REGULAR,
        help_text="Regular staff can check in at any branch and the branch is recorded on "
                  "every punch. Branch staff are held to their home branch only.")
    extra_branches = models.ManyToManyField(
        Branch, blank=True, related_name="visiting_staff",
        help_text="For branch staff only: extra branches they may also punch at, for "
                  "covering short-staffed days. Regular staff already have every branch.")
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

    def allowed_branches(self):
        """Every calibrated branch this worker may punch at.

        Regular staff get all of them; branch staff get their home branch plus
        any extras head office ticked. Uncalibrated branches are excluded — a
        branch with no coordinates can't be geofenced, so it can't be punched at.
        """
        if self.staff_type == self.REGULAR:
            qs = Branch.objects.all()
        else:
            ids = [b.id for b in self.extra_branches.all()]
            if self.branch_id:
                ids.append(self.branch_id)
            if not ids:
                return []
            qs = Branch.objects.filter(id__in=ids)
        return [b for b in qs if b.calibrated()]

    @property
    def is_multi_branch(self):
        return self.staff_type == self.REGULAR or self.extra_branches.exists()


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
    # SET_NULL, not CASCADE: deleting a staff account must never wipe payroll
    # history. The snapshot fields below keep the row readable afterwards.
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="punches")
    worker_name = models.CharField(
        max_length=120, blank=True,
        help_text="Name frozen onto the punch, so past months still read correctly "
                  "after a rename or a deleted account.")
    worker_code = models.CharField(max_length=30, blank=True)
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True)
    kind = models.CharField(max_length=3, choices=KIND)
    at = models.DateTimeField(default=timezone.now)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    distance_m = models.FloatField(null=True, blank=True)
    accuracy_m = models.FloatField(
        null=True, blank=True, verbose_name="GPS accuracy (m)",
        help_text="What the phone said its margin of error was for this fix, in metres. "
                  "Blank on punches head office entered by hand.")
    flagged = models.BooleanField(default=False)

    class Meta:
        ordering = ["at"]
        indexes = [
            models.Index(fields=["user", "at"]),   # per-worker day/month lookups
            models.Index(fields=["at"]),           # report date-range scans
        ]

    def __str__(self):
        return (f"{self.display_name} {self.kind} {self.at:%Y-%m-%d %H:%M}"
                f"{' (flagged)' if self.flagged else ''}")

    def save(self, *args, **kwargs):
        # stamp the snapshot once, from whoever the punch belongs to right now
        if self.user_id and not self.worker_name:
            prof = getattr(self.user, "profile", None)
            self.worker_name = (prof.name if prof else self.user.username)[:120]
            if prof and prof.emp_code:
                self.worker_code = prof.emp_code[:30]
        super().save(*args, **kwargs)

    @property
    def display_name(self):
        """Live profile name while the account exists, frozen snapshot after."""
        if self.user_id:
            prof = getattr(self.user, "profile", None)
            return prof.name if prof else self.user.username
        return self.worker_name or "(deleted staff)"

    @property
    def away(self):
        """Punched somewhere other than their home branch. Regular staff are
        allowed to, so this never blocks — it just keeps the movement visible
        in reports instead of silently disappearing."""
        if not (self.branch_id and self.user_id):
            return False
        prof = getattr(self.user, "profile", None)
        return bool(prof and prof.branch_id and prof.branch_id != self.branch_id)

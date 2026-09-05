"""Django admin = the raw data editor and the only place site-wide settings
live. Day-to-day staff add/remove and reports stay in the app pages; this is
for branding, policy numbers, fixing punches and deep edits.

Deletion, deliberately, has two different doors (see UserAdmin below):
"Delete" keeps attendance history, "Purge" destroys it.
"""
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Q
from django.utils.html import format_html

from .models import Branch, WorkerProfile, Punch, AttendanceRequest, SiteSettings


# --- admin site branding, driven by SiteSettings instead of code -------------
def _brand():
    cfg = SiteSettings.load()
    admin.site.site_header = f"{cfg.company_name} — Attendance admin"
    admin.site.site_title = cfg.company_name
    admin.site.index_title = "Site administration"


class BrandedAdminSiteMixin:
    """Refresh the header from SiteSettings on each admin page render, so a
    rename in Site settings shows up immediately rather than after a restart."""

    def changelist_view(self, request, extra_context=None):
        _brand()
        return super().changelist_view(request, extra_context)

    def changeform_view(self, request, *args, **kwargs):
        _brand()
        return super().changeform_view(request, *args, **kwargs)


@admin.register(SiteSettings)
class SiteSettingsAdmin(BrandedAdminSiteMixin, admin.ModelAdmin):
    """Single row. Everything head office can rebrand or retune without a deploy."""
    fieldsets = (
        ("Company", {
            "fields": ("company_name", "app_name", "support_note"),
        }),
        ("Logos", {
            "description": "Uploads replace the previous file. Each one is scaled to fit — "
                           "nothing is cropped — so exact pixel sizes are a guide, not a rule.",
            "fields": ("login_logo", "login_logo_preview",
                       "admin_logo", "admin_logo_preview",
                       "app_icon", "app_icon_preview", "accent"),
        }),
        ("Attendance policy", {
            "description": "These used to be fixed in code. Changes apply within 30 seconds.",
            "fields": ("duty_minutes", "setup_credit_min", "punch_gap_sec", "reveal_ms",
                       "gps_max_accuracy_m"),
        }),
    )
    readonly_fields = ("login_logo_preview", "admin_logo_preview", "app_icon_preview")

    def _preview(self, img, bg):
        if not img:
            return "— nothing uploaded, a text fallback is used —"
        return format_html(
            '<img src="{}" style="max-height:80px;max-width:320px;padding:8px;'
            'background:{};border-radius:6px">', img.url, bg)

    @admin.display(description="Current sign-in logo")
    def login_logo_preview(self, obj):
        return self._preview(obj.login_logo, "#0f1720")

    @admin.display(description="Current admin logo")
    def admin_logo_preview(self, obj):
        return self._preview(obj.admin_logo, "#2b323b")

    @admin.display(description="Current app icon")
    def app_icon_preview(self, obj):
        return self._preview(obj.app_icon, "#eef1f4")

    def has_add_permission(self, request):
        # the row is created on first read; adding a second would be meaningless
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        """Skip the pointless one-row list and open the form directly."""
        from django.shortcuts import redirect
        from django.urls import reverse
        cfg = SiteSettings.load()
        return redirect(reverse("admin:clock_sitesettings_change", args=[cfg.pk]))


@admin.register(Branch)
class BranchAdmin(BrandedAdminSiteMixin, admin.ModelAdmin):
    list_display = ("name", "lat", "lon", "radius_m", "calibrated", "staff_count")
    search_fields = ("name",)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _staff=Count("workerprofile", filter=Q(workerprofile__user__is_active=True)))

    @admin.display(description="active staff", ordering="_staff")
    def staff_count(self, obj):
        return obj._staff


@admin.register(WorkerProfile)
class WorkerProfileAdmin(BrandedAdminSiteMixin, admin.ModelAdmin):
    list_display = ("user", "full_name", "phone", "designation",
                    "branch", "staff_type", "punches_at", "active")
    list_filter = ("staff_type", "branch", "user__is_active")
    # phone is the identifier now, so it is what you look staff up by
    search_fields = ("user__username", "full_name", "phone")
    autocomplete_fields = ("user",)
    filter_horizontal = ("extra_branches",)
    fieldsets = (
        (None, {"fields": ("user", "full_name", "phone", "designation", "join_date")}),
        ("Where they may check in", {
            "description": "Regular staff can punch at any branch and every punch records "
                           "which one. Branch staff are limited to their home branch, plus "
                           "any extras ticked here.",
            "fields": ("staff_type", "branch", "extra_branches"),
        }),
        ("Shown on their own phone", {"fields": ("nickname", "photo")}),
        ("Device binding", {
            "classes": ("collapse",),
            "fields": ("device_id", "pending_device_id", "pending_device_at"),
        }),
    )

    def get_queryset(self, request):
        return (super().get_queryset(request)
                .select_related("user", "branch")
                .prefetch_related("extra_branches"))

    @admin.display(description="may punch at")
    def punches_at(self, obj):
        if obj.staff_type == WorkerProfile.REGULAR:
            return "any branch"
        extra = len(obj.extra_branches.all())       # prefetched, no extra query
        return f"home + {extra} more" if extra else "home branch only"

    @admin.display(boolean=True, description="can sign in")
    def active(self, obj):
        return obj.user.is_active

    # Every worker was defaulted to "regular" when staff types were introduced,
    # so fixing a batch needs to be two clicks, not one form per person.
    actions = ["make_regular", "make_branch_only"]

    @admin.action(description="Staff type → Regular (may punch at any branch)")
    def make_regular(self, request, queryset):
        n = queryset.update(staff_type=WorkerProfile.REGULAR)
        self.message_user(
            request, f"{n} staff member{'s' if n != 1 else ''} set to regular — they may now "
                     "check in at any branch, and each punch records which one.",
            messages.SUCCESS)

    @admin.action(description="Staff type → Branch staff (home branch only)")
    def make_branch_only(self, request, queryset):
        n = queryset.update(staff_type=WorkerProfile.BRANCH_ONLY)
        nobranch = queryset.filter(branch__isnull=True).count()
        self.message_user(
            request, f"{n} staff member{'s' if n != 1 else ''} limited to their home branch.",
            messages.SUCCESS)
        if nobranch:
            # branch-only with no home branch = allowed_branches() is empty = cannot punch
            self.message_user(
                request, f"{nobranch} of them has no home branch set, so they cannot check in "
                         "at all until you give them one.", messages.WARNING)


@admin.register(AttendanceRequest)
class AttendanceRequestAdmin(BrandedAdminSiteMixin, admin.ModelAdmin):
    list_display = ("user", "date", "time_in", "time_out", "status", "created_at")
    list_filter = ("status", "branch")
    search_fields = ("user__username",)
    date_hierarchy = "date"
    autocomplete_fields = ("user",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "branch")


@admin.register(Punch)
class PunchAdmin(BrandedAdminSiteMixin, admin.ModelAdmin):
    list_display = ("who", "branch", "away_flag", "kind", "at", "distance_m", "flagged")
    list_filter = ("flagged", "branch", "kind")
    search_fields = ("user__username", "worker_name", "worker_code")
    date_hierarchy = "at"
    autocomplete_fields = ("user", "branch")
    # left editable on purpose: once an account is gone, the frozen name is the
    # only handle on the row, so a typo in it has to be fixable

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user__profile", "branch")

    @admin.display(description="staff", ordering="worker_name")
    def who(self, obj):
        return obj.display_name

    @admin.display(boolean=True, description="away")
    def away_flag(self, obj):
        return obj.away


# --- User: the two deletion doors -------------------------------------------
# clock is last in INSTALLED_APPS so auth's admin has already claimed User, but
# don't hard-fail if that order ever changes.
try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass


class WorkerProfileInline(admin.StackedInline):
    """Employee details on the SAME page as the login account, so changing a
    username and a branch isn't two separate trips."""
    model = WorkerProfile
    can_delete = False
    filter_horizontal = ("extra_branches",)
    verbose_name_plural = "Employee details"
    fieldsets = (
        (None, {"fields": ("full_name", "phone", "designation", "join_date")}),
        ("Where they may check in", {
            "fields": ("staff_type", "branch", "extra_branches"),
        }),
        ("Shown on their own phone", {"fields": ("nickname", "photo")}),
        ("Device binding", {
            "classes": ("collapse",),
            "description": "Clear the primary device to let them bind a new phone on next sign-in.",
            "fields": ("device_id", "pending_device_id", "pending_device_at"),
        }),
    )


@admin.register(User)
class UserAdmin(BrandedAdminSiteMixin, DjangoUserAdmin):
    """Standard Django user admin — username, password, names, email, active and
    permissions all editable — plus the employee record inline and an explicit purge.

    Plain delete is now SAFE: Punch.user is SET_NULL with a frozen name on each
    row, so attendance history survives and past months still export correctly.
    Purge is the destructive option, and says so.
    """
    inlines = [WorkerProfileInline]
    list_display = ("username", "full_name", "branch", "staff_kind",
                    "is_active", "is_staff", "punch_count")
    list_filter = ("is_active", "is_staff", "profile__staff_type", "profile__branch")
    search_fields = ("username", "first_name", "last_name", "email",
                     "profile__full_name", "profile__phone")
    actions = ["purge_with_attendance"]

    def get_inline_instances(self, request, obj=None):
        # the add form has no user row yet for the profile to hang off
        return super().get_inline_instances(request, obj) if obj else []

    def get_queryset(self, request):
        # prefetch extra_branches so staff_kind() doesn't fire a COUNT per row
        return (super().get_queryset(request)
                .select_related("profile__branch")
                .prefetch_related("profile__extra_branches")
                .annotate(_punches=Count("punches", distinct=True)))

    @admin.display(description="name")
    def full_name(self, obj):
        prof = getattr(obj, "profile", None)
        return prof.name if prof else "—"

    @admin.display(description="home branch", ordering="profile__branch__name")
    def branch(self, obj):
        prof = getattr(obj, "profile", None)
        return prof.branch.name if prof and prof.branch else "—"

    @admin.display(description="may punch at", ordering="profile__staff_type")
    def staff_kind(self, obj):
        prof = getattr(obj, "profile", None)
        if not prof:
            return "—"
        if prof.staff_type == WorkerProfile.REGULAR:
            return "any branch"
        extra = len(prof.extra_branches.all())      # prefetched, no extra query
        return f"home + {extra} more" if extra else "home branch only"

    @admin.display(description="attendance rows", ordering="_punches")
    def punch_count(self, obj):
        return obj._punches

    def delete_model(self, request, obj):
        n = obj.punches.count()
        super().delete_model(request, obj)
        if n:
            messages.info(request, f"{n} attendance record{'s' if n != 1 else ''} kept, "
                                   "with the name frozen on each. Reports and exports for "
                                   "past months are unchanged.")

    def delete_queryset(self, request, queryset):
        n = Punch.objects.filter(user__in=queryset).count()
        super().delete_queryset(request, queryset)
        if n:
            messages.info(request, f"{n} attendance record{'s' if n != 1 else ''} kept, "
                                   "with the name frozen on each.")

    @admin.action(description="⚠ PURGE: delete staff AND erase all their attendance")
    def purge_with_attendance(self, request, queryset):
        """The irreversible one. Use for a mistaken account or a data-protection
        request — NOT for someone who simply left, since payroll history goes too."""
        if queryset.filter(is_superuser=True).exists():
            self.message_user(
                request, "Refused: the selection includes a superuser. Purge is blocked for "
                         "superusers so an administrator cannot be erased by mistake.",
                messages.ERROR)
            return
        with transaction.atomic():
            wiped = Punch.objects.filter(user__in=queryset).delete()[0]
            names = ", ".join(queryset.values_list("username", flat=True)[:5])
            gone = queryset.count()
            queryset.delete()
        self.message_user(
            request,
            f"Purged {gone} account{'s' if gone != 1 else ''} ({names}) and erased "
            f"{wiped} attendance record{'s' if wiped != 1 else ''}. This cannot be undone.",
            messages.WARNING)

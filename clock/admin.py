"""Django admin = the raw data editor. Day-to-day staff add/remove and
reports live in the app pages; this is for fixing punches and deep edits."""
from django.contrib import admin
from django.db.models import Count, Q

from .models import Branch, WorkerProfile, Punch, AttendanceRequest


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ("name", "lat", "lon", "radius_m", "calibrated", "staff_count")

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _staff=Count("workerprofile", filter=Q(workerprofile__user__is_active=True)))

    def staff_count(self, obj):
        return obj._staff


@admin.register(WorkerProfile)
class WorkerProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "full_name", "emp_code", "designation", "branch", "active")
    list_filter = ("branch", "user__is_active")
    search_fields = ("user__username", "full_name", "emp_code")
    autocomplete_fields = ("user",)
    def active(self, obj):
        return obj.user.is_active
    active.boolean = True


@admin.register(AttendanceRequest)
class AttendanceRequestAdmin(admin.ModelAdmin):
    list_display = ("user", "date", "time_in", "time_out", "status", "created_at")
    list_filter = ("status", "branch")
    search_fields = ("user__username",)
    date_hierarchy = "date"


@admin.register(Punch)
class PunchAdmin(admin.ModelAdmin):
    list_display = ("user", "branch", "kind", "at", "distance_m", "flagged")
    list_filter = ("flagged", "branch", "kind")
    search_fields = ("user__username",)
    date_hierarchy = "at"

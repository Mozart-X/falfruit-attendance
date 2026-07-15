from django.urls import path
from django.views.generic import RedirectView
from . import views

urlpatterns = [
    # worker-facing
    path("", views.clock, name="clock"),
    path("punch/", views.punch, name="punch"),
    path("calibrate/", views.calibrate, name="calibrate"),
    path("request/", views.request_attendance, name="request_attendance"),
    path("profile/", views.profile, name="profile"),
    path("device-check/", views.device_check, name="device_check"),
    path("device-request/", views.device_request, name="device_request"),
    # head-office read
    path("dashboard/", views.dashboard, name="dashboard"),
    path("employees/", views.employees, name="employees"),
    path("summary/", views.summary, name="summary"),
    path("monthly/", views.monthly, name="monthly"),
    path("requests/", views.requests_list, name="requests_list"),
    path("branches/", views.branches, name="branches"),
    path("branch/", RedirectView.as_view(pattern_name="branches", permanent=False)),
    path("branch/<int:bid>/", views.branch_detail, name="branch_detail"),
    path("worker/<int:uid>/", views.worker_month, name="worker_month"),
    path("export/", views.export_xlsx, name="export"),
    # staff management (one home: Employees page)
    path("staff/new/", views.create_staff, name="create_staff"),
    # branch management (one home: Branches page)
    path("branch/new/", views.branch_create, name="branch_create"),
    path("branch/<int:bid>/edit/", views.branch_edit, name="branch_edit"),
    path("branch/<int:bid>/delete/", views.branch_delete, name="branch_delete"),
    path("worker/<int:uid>/day/", views.worker_day, name="worker_day"),
    path("worker/<int:uid>/day/save/", views.worker_day_save, name="worker_day_save"),
    path("worker/<int:uid>/edit/", views.worker_edit, name="worker_edit"),
    path("worker/<int:uid>/resetpw/", views.worker_reset_password, name="worker_reset_password"),
    path("worker/<int:uid>/dormant/", views.staff_dormant, name="staff_dormant"),
    path("worker/<int:uid>/activate/", views.staff_activate, name="staff_activate"),
    path("request/<int:rid>/approve/", views.request_approve, name="request_approve"),
    path("request/<int:rid>/reject/", views.request_reject, name="request_reject"),
    path("device/<int:uid>/approve/", views.device_approve, name="device_approve"),
    path("device/<int:uid>/reject/", views.device_reject, name="device_reject"),
]

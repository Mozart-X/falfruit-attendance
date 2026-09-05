"""Views are split by who uses them:

- worker.py   the punch page + JSON API a worker's phone hits (+ role landing)
- reports.py  head-office read pages (dashboard, employees, reports)
- manage.py   head-office writes (staff, PIS, branch setup, manual days)
- requests.py worker attendance requests + head-office approval
- export.py   Excel export
- pwa.py      manifest + service worker
- errors.py   friendly CSRF-failure page
- auth.py     sign-in page (re-brands the context Django overwrites)
- _common.py  shared guard/month helpers
"""
from .worker import home, clock, punch, profile, device_check, device_request
from .reports import (dashboard, employees, summary, monthly,
                      branches, branch_detail, worker_month)
from .manage import (worker_day, worker_day_save, worker_edit, worker_reset_password,
                     create_staff, staff_dormant, staff_activate,
                     branch_create, branch_edit, branch_delete)
from .requests import (request_attendance, requests_list,
                       request_approve, request_reject,
                       device_approve, device_reject)
from .export import export_xlsx
from .pwa import manifest, service_worker
from .errors import csrf_failure
from .auth import BrandedLoginView

__all__ = [
    "home", "clock", "punch", "profile", "device_check", "device_request",
    "dashboard", "employees", "summary", "monthly",
    "branches", "branch_detail", "worker_month",
    "worker_day", "worker_day_save", "worker_edit", "worker_reset_password",
    "create_staff", "staff_dormant", "staff_activate",
    "branch_create", "branch_edit", "branch_delete",
    "request_attendance", "requests_list", "request_approve", "request_reject",
    "device_approve", "device_reject",
    "export_xlsx", "manifest", "service_worker", "csrf_failure",
    "BrandedLoginView",
]

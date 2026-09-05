"""Regressions for the bugs found in the September 2026 audit.

Each test names the defect it pins down. They are grouped by what breaks when
they fail: a crash, a wrong number, or something readable that should not be.
"""
import json
import os
from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.admin.models import LogEntry
from django.core.exceptions import ValidationError
from django.test import TestCase, Client
from django.utils import timezone

from openpyxl import load_workbook

from .hours import day_moved
from .models import Branch, WorkerProfile, Punch, SiteSettings
from .nepdate import today_bs, to_bs_parts


def at_hour(d, hour):
    return timezone.make_aware(timezone.datetime.combine(
        d, timezone.datetime.min.time()).replace(hour=hour))


class CrashRegressions(TestCase):
    """Pages that returned a 500 on ordinary data."""

    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)
        self.by, self.bm = today_bs()

    def test_export_survives_a_deleted_worker(self):
        """Punch.user is SET_NULL, so keying the export on the User object hit
        None.username and 500'd every month a departed worker had worked."""
        u = User.objects.create_user("gone", password="x")
        WorkerProfile.objects.create(user=u, branch=self.b, full_name="Gone Person",
                                     emp_code="E9")
        d = timezone.localdate()
        Punch.objects.create(user=u, branch=self.b, kind="IN", at=at_hour(d, 9))
        Punch.objects.create(user=u, branch=self.b, kind="OUT", at=at_hour(d, 17))
        u.delete()

        r = self.c.get(f"/clock/export/?y={self.by}&m={self.bm}")
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(BytesIO(r.content))["Summary"]
        rows = [row[0].value for row in ws.iter_rows(min_row=4)]
        self.assertIn("Gone Person", rows)       # frozen name, still in payroll

    def test_two_deleted_workers_stay_separate_in_the_export(self):
        d = timezone.localdate()
        for name in ("First Gone", "Second Gone"):
            u = User.objects.create_user(name.replace(" ", ""), password="x")
            WorkerProfile.objects.create(user=u, branch=self.b, full_name=name)
            Punch.objects.create(user=u, branch=self.b, kind="IN", at=at_hour(d, 9))
            Punch.objects.create(user=u, branch=self.b, kind="OUT", at=at_hour(d, 17))
            u.delete()

        r = self.c.get(f"/clock/export/?y={self.by}&m={self.bm}")
        ws = load_workbook(BytesIO(r.content))["Summary"]
        names = [row[0].value for row in ws.iter_rows(min_row=4) if row[0].value]
        self.assertEqual(sorted(names), ["First Gone", "Second Gone"])

    def test_export_junk_id_is_404_not_500(self):
        for qs in ("worker=abc", "branch=", "worker=zzz"):
            r = self.c.get(f"/clock/export/?y={self.by}&m={self.bm}&{qs}")
            self.assertIn(r.status_code, (200, 404), qs)

    def test_create_staff_junk_branch_id_does_not_500(self):
        r = self.c.post("/clock/staff/new/",
                        {"username": "newguy", "password": "pass1234", "branch": "abc"})
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(User.objects.get(username="newguy").profile.branch)

    def test_renaming_a_branch_onto_another_is_refused_not_a_500(self):
        other = Branch.objects.create(name="Taken", lat=27.8, lon=85.4)
        r = self.c.post(f"/clock/branch/{other.id}/edit/",
                        {"name": "a", "lat": "27.8", "lon": "85.4", "radius_m": "80"})
        self.assertEqual(r.status_code, 302)
        other.refresh_from_db()
        self.assertEqual(other.name, "Taken")


class PayrollNumberRegressions(TestCase):
    """Wrong hours are worse than a crash: nobody notices."""

    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)

    def test_two_workers_sharing_a_name_get_two_rows(self):
        """The daily report grouped on the DISPLAYED name, so two people both
        called Ram Bahadur became one row: one vanished from the day and the
        other appeared to have worked both shifts."""
        d = timezone.localdate()
        for uname in ("ram1", "ram2"):
            u = User.objects.create_user(uname, password="x")
            WorkerProfile.objects.create(user=u, branch=self.b, full_name="Ram Bahadur")
            Punch.objects.create(user=u, branch=self.b, kind="IN", at=at_hour(d, 9))
            Punch.objects.create(user=u, branch=self.b, kind="OUT", at=at_hour(d, 17))

        rows = self.c.get("/clock/summary/").context["rows"]
        mine = [r for r in rows if r["worker"] == "Ram Bahadur"]
        self.assertEqual(len(mine), 2)
        self.assertEqual({r["worked"] for r in mine}, {"8h 0m"})     # 8h each
        self.assertEqual(len({r["worker_id"] for r in mine}), 2)     # distinct people

    def test_day_editor_keeps_each_half_of_a_moved_shift(self):
        """Opening at Home and closing at Other is allowed for regular staff.
        Fixing a typo in the times used to rewrite BOTH punches to one branch,
        erasing the move from every report."""
        other = Branch.objects.create(name="B", lat=27.8, lon=85.4, radius_m=80)
        u = User.objects.create_user("mv", password="x")
        WorkerProfile.objects.create(user=u, branch=self.b,
                                     staff_type=WorkerProfile.REGULAR)
        day = timezone.localdate() - timedelta(days=2)
        Punch.objects.create(user=u, branch=self.b, kind="IN", at=at_hour(day, 9))
        Punch.objects.create(user=u, branch=other, kind="OUT", at=at_hour(day, 17))

        y, m, dd = to_bs_parts(day)
        self.c.post(f"/clock/worker/{u.id}/day/save/", {
            "date_y": y, "date_m": m, "date_d": dd,
            "time_in": ["09:30"], "time_out": ["17:30"]})

        got = [(p.kind, p.branch.name) for p in
               u.punches.filter(at__date=day).order_by("at")]
        self.assertEqual(got, [("IN", "A"), ("OUT", "B")])
        self.assertTrue(day_moved(list(u.punches.filter(at__date=day))))

    def test_a_new_row_added_by_the_editor_uses_the_days_branch(self):
        other = Branch.objects.create(name="B", lat=27.8, lon=85.4, radius_m=80)
        u = User.objects.create_user("mv2", password="x")
        WorkerProfile.objects.create(user=u, branch=self.b,
                                     staff_type=WorkerProfile.REGULAR)
        day = timezone.localdate() - timedelta(days=2)
        Punch.objects.create(user=u, branch=other, kind="IN", at=at_hour(day, 9))
        Punch.objects.create(user=u, branch=other, kind="OUT", at=at_hour(day, 12))

        y, m, dd = to_bs_parts(day)
        self.c.post(f"/clock/worker/{u.id}/day/save/", {
            "date_y": y, "date_m": m, "date_d": dd,
            "time_in": ["09:00", "13:00"], "time_out": ["12:00", "17:00"]})
        got = {p.branch.name for p in u.punches.filter(at__date=day)}
        self.assertEqual(got, {"B"})     # the added pair follows the day, not home


class InputHardening(TestCase):
    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)

    def test_overlong_text_is_trimmed_to_the_column(self):
        """SQLite does not enforce max_length, so this only failed on a real
        database, or produced a corrupt export."""
        u = User.objects.create_user("big", password="x")
        WorkerProfile.objects.create(user=u, branch=self.b)
        self.c.post(f"/clock/worker/{u.id}/edit/",
                    {"full_name": "N" * 500, "designation": "D" * 300,
                     "phone": "9" * 90})
        p = WorkerProfile.objects.get(user=u)
        self.assertEqual(len(p.full_name), 120)
        self.assertEqual(len(p.designation), 80)
        self.assertEqual(len(p.phone), 30)
        # emp_code is no longer written by this form at all — it was dropped
        # from every screen when phone became the identifier
        self.assertEqual(p.emp_code, "")

    def test_impossible_branch_coordinates_are_refused(self):
        self.c.post(f"/clock/branch/{self.b.id}/edit/",
                    {"name": "A", "lat": "999", "lon": "85.3", "radius_m": "80"})
        self.b.refresh_from_db()
        self.assertEqual(self.b.lat, 27.7)          # unchanged
        self.c.post(f"/clock/branch/{self.b.id}/edit/",
                    {"name": "A", "lat": "27.7", "lon": "5000", "radius_m": "80"})
        self.b.refresh_from_db()
        self.assertEqual(self.b.lon, 85.3)

    def test_valid_coordinates_still_save(self):
        self.c.post(f"/clock/branch/{self.b.id}/edit/",
                    {"name": "A", "lat": "-33.86", "lon": "151.2", "radius_m": "120"})
        self.b.refresh_from_db()
        self.assertEqual((self.b.lat, self.b.lon, self.b.radius_m), (-33.86, 151.2, 120))

    def test_radius_is_clamped_to_a_range_that_still_fences(self):
        from .views.manage import RADIUS_MIN_M, RADIUS_MAX_M
        self.c.post(f"/clock/branch/{self.b.id}/edit/",
                    {"name": "A", "lat": "27.7", "lon": "85.3", "radius_m": "50000000"})
        self.b.refresh_from_db()
        self.assertEqual(self.b.radius_m, RADIUS_MAX_M)
        self.c.post(f"/clock/branch/{self.b.id}/edit/",
                    {"name": "A", "lat": "27.7", "lon": "85.3", "radius_m": "1"})
        self.b.refresh_from_db()
        self.assertEqual(self.b.radius_m, RADIUS_MIN_M)


class InjectionRegressions(TestCase):
    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)

    def test_branch_name_cannot_close_the_script_block(self):
        Branch.objects.create(name="</script><b>pwned</b>",
                              lat=27.7, lon=85.3, radius_m=80)
        u = User.objects.create_user("w", password="x")
        WorkerProfile.objects.create(user=u, branch=self.b,
                                     staff_type=WorkerProfile.REGULAR)
        c = Client()
        c.force_login(u)
        html = c.get("/clock/").content.decode()
        self.assertNotIn("</script><b>pwned</b>", html)

    def test_the_escaped_fences_are_still_valid_json(self):
        Branch.objects.create(name="</script>", lat=27.75, lon=85.35, radius_m=80)
        u = User.objects.create_user("w2", password="x")
        WorkerProfile.objects.create(user=u, branch=self.b,
                                     staff_type=WorkerProfile.REGULAR)
        c = Client()
        c.force_login(u)
        raw = c.get("/clock/").context["fences"]
        names = {f["name"] for f in json.loads(raw)}
        self.assertIn("</script>", names)                # round-trips intact

    def test_a_junk_accent_cannot_rewrite_the_stylesheet(self):
        # update() bypasses validation, standing in for a row written before the
        # validator existed
        payload = "red;}*{display:none"
        s = SiteSettings.load()
        SiteSettings.objects.filter(pk=s.pk).update(accent=payload)
        c = Client()
        c.force_login(self.staff)
        html = c.get("/clock/dashboard/").content.decode()
        self.assertNotIn(payload, html)                  # never reaches the CSS
        self.assertIn("--teal:#17a2b8", html)            # falls back to the default

    def test_a_real_accent_still_reaches_the_page(self):
        s = SiteSettings.load()
        s.accent = "#ff8800"
        s.save()
        c = Client()
        c.force_login(self.staff)
        self.assertContains(c.get("/clock/dashboard/"), "#ff8800")

    def test_admin_refuses_to_save_a_junk_accent(self):
        s = SiteSettings.load()
        s.accent = "red;}*{display:none"
        with self.assertRaises(ValidationError):
            s.full_clean()


class MediaPrivacy(TestCase):
    """Staff photos were readable by anyone who could guess the URL, and the
    filenames are sequential user ids."""

    def setUp(self):
        photo_dir = os.path.join(settings.MEDIA_ROOT, "staff_photos")
        os.makedirs(photo_dir, exist_ok=True)
        self.photo = os.path.join(photo_dir, "test-audit-photo.jpg")
        with open(self.photo, "wb") as fh:
            fh.write(b"pretend-jpeg")

        brand_dir = os.path.join(settings.MEDIA_ROOT, "branding")
        os.makedirs(brand_dir, exist_ok=True)
        self.logo = os.path.join(brand_dir, "test-audit-logo.png")
        with open(self.logo, "wb") as fh:
            fh.write(b"pretend-png")

    def tearDown(self):
        for f in (self.photo, self.logo):
            if os.path.exists(f):
                os.remove(f)

    @staticmethod
    def _fetch(client, url):
        """serve() answers with a FileResponse that holds the file open, and
        Windows will not unlink an open file. Drain and close before tearDown."""
        r = client.get(url)
        if r.status_code == 200:
            b"".join(r.streaming_content)
        r.close()
        return r

    def test_anonymous_cannot_read_a_staff_photo(self):
        r = self._fetch(Client(), "/media/staff_photos/test-audit-photo.jpg")
        self.assertNotEqual(r.status_code, 200)

    def test_a_signed_in_user_can_read_it(self):
        u = User.objects.create_user("looker", password="x")
        c = Client()
        c.force_login(u)
        r = self._fetch(c, "/media/staff_photos/test-audit-photo.jpg")
        self.assertEqual(r.status_code, 200)

    def test_branding_stays_public(self):
        """The sign-in page and the PWA manifest are fetched before login."""
        r = self._fetch(Client(), "/media/branding/test-audit-logo.png")
        self.assertEqual(r.status_code, 200)


class AuditTrail(TestCase):
    """audit.record() called LogEntry.objects.log_action(), removed in Django 6.
    Every call raised AttributeError into a bare `except`, so the admin history
    and `manage.py geofence_report` had been empty since the upgrade."""

    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)

    def test_a_branch_edit_lands_in_the_admin_log(self):
        self.c.post(f"/clock/branch/{self.b.id}/edit/",
                    {"name": "A", "lat": "27.71", "lon": "85.31", "radius_m": "90"})
        self.assertEqual(LogEntry.objects.count(), 1)
        e = LogEntry.objects.get()
        self.assertEqual(e.user, self.staff)
        self.assertIn("27.71", e.change_message)
        self.assertEqual(e.object_id, str(self.b.pk))

    def test_an_unchanged_save_logs_nothing(self):
        self.c.post(f"/clock/branch/{self.b.id}/edit/",
                    {"name": "A", "lat": "27.7", "lon": "85.3", "radius_m": "80"})
        self.assertEqual(LogEntry.objects.count(), 0)


class AdminReachability(TestCase):
    def test_every_editable_setting_appears_in_the_admin_form(self):
        """gps_max_accuracy_m existed, was enforced on every punch, and was
        missing from the fieldsets, so nobody could ever change it."""
        from .admin import SiteSettingsAdmin
        shown = set()
        for _label, opts in SiteSettingsAdmin.fieldsets:
            shown |= set(opts["fields"])
        editable = {f.name for f in SiteSettings._meta.fields if f.name != "id"}
        self.assertEqual(editable - shown, set())


class LoginPageBranding(TestCase):
    """Django's LoginView sets `site` in its own context, which beats the
    clock.context.site processor. On the sign-in page `site` was therefore a
    RequestSite with no branding fields, and Django resolves a missing attribute
    to "" instead of raising -- so the uploaded logo, the company-name fallback
    and the support note were all silently blank, and always had been."""

    def test_site_in_the_login_context_is_our_settings_row(self):
        r = Client().get("/login/")
        self.assertIsInstance(r.context["site"], SiteSettings)

    def test_company_name_falls_back_onto_the_page(self):
        s = SiteSettings.load()
        s.company_name = "Fal Fruit Nepal"
        s.login_logo = None
        s.save()
        self.assertContains(Client().get("/login/"), "Fal Fruit Nepal")

    def test_an_uploaded_logo_is_rendered(self):
        s = SiteSettings.load()
        s.login_logo = "branding/login_logo.png"
        s.save()
        html = Client().get("/login/").content.decode()
        self.assertIn("/media/branding/login_logo.png", html)
        self.assertIn('class="logo"', html)

    def test_the_support_note_shows(self):
        s = SiteSettings.load()
        s.support_note = "Call head office on 01-4000000"
        s.save()
        self.assertContains(Client().get("/login/"), "Call head office on 01-4000000")


class DailyReportIsMonthScoped(TestCase):
    """Daily showed a rolling 62 days, so a Bhadra table trailed into Shrawan
    with no divider. It is now one BS month, with the same nav as Monthly."""

    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.u = User.objects.create_user("w", password="x")
        WorkerProfile.objects.create(user=self.u, branch=self.b, full_name="Worker One")
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)

    def _day(self, d):
        Punch.objects.create(user=self.u, branch=self.b, kind="IN", at=at_hour(d, 9))
        Punch.objects.create(user=self.u, branch=self.b, kind="OUT", at=at_hour(d, 17))

    def test_previous_month_is_not_mixed_in(self):
        from .nepdate import month_range_ad
        y, m = today_bs()
        start, _end = month_range_ad(y, m)
        self._day(timezone.localdate())          # this month
        self._day(start - timedelta(days=1))     # last day of the previous month

        rows = self.c.get("/clock/summary/").context["rows"]
        self.assertEqual(len(rows), 1)           # only this month's day

    def test_the_previous_month_is_reachable_via_the_nav(self):
        from .nepdate import month_range_ad
        y, m = today_bs()
        start, _end = month_range_ad(y, m)
        prev_day = start - timedelta(days=1)
        self._day(prev_day)

        r = self.c.get("/clock/summary/")
        self.assertEqual(len(r.context["rows"]), 0)
        # follow the nav's own prev link
        prev = self.c.get(f"/clock/summary/?y={r.context['prev_y']}&m={r.context['prev_m']}")
        self.assertEqual(len(prev.context["rows"]), 1)

    def test_the_month_nav_is_rendered(self):
        r = self.c.get("/clock/summary/")
        self.assertContains(r, "prev")
        self.assertContains(r, "next")
        self.assertContains(r, r.context["month_name"])

    def test_junk_month_params_fall_back_to_this_month(self):
        for qs in ("?y=abc&m=99", "?y=1&m=0", "?m=13", ""):
            self.assertEqual(self.c.get(f"/clock/summary/{qs}").status_code, 200, qs)


class LoginThrottle(TestCase):
    """Per-address, never per-account, and generous enough that honest fumbling
    never sees it."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        User.objects.create_user("worker", password="rightpass1")

    def _bad(self, c, ip="203.0.113.9", n=1):
        for _ in range(n):
            r = c.post("/login/", {"username": "worker", "password": "wrong"},
                       HTTP_CF_CONNECTING_IP=ip)
        return r

    def test_a_few_typos_are_never_throttled(self):
        from .throttle import MAX_FAILURES
        c = Client()
        self._bad(c, n=MAX_FAILURES - 1)
        r = c.post("/login/", {"username": "worker", "password": "rightpass1"},
                   HTTP_CF_CONNECTING_IP="203.0.113.9")
        self.assertEqual(r.status_code, 302)        # signed in, no friction

    def test_sustained_guessing_is_paused(self):
        from .throttle import MAX_FAILURES
        c = Client()
        self._bad(c, n=MAX_FAILURES)
        r = c.post("/login/", {"username": "worker", "password": "rightpass1"},
                   HTTP_CF_CONNECTING_IP="203.0.113.9")
        self.assertEqual(r.status_code, 200)        # not signed in
        self.assertContains(r, "Too many sign-in attempts")

    def test_one_address_being_throttled_does_not_affect_anyone_else(self):
        """The whole point: no account lockout, and no shared bucket. Behind
        nginx+Cloudflare every request has REMOTE_ADDR 127.0.0.1, so keying on
        that would lock out the entire company at once."""
        from .throttle import MAX_FAILURES
        attacker = Client()
        self._bad(attacker, ip="198.51.100.7", n=MAX_FAILURES)

        victim = Client()
        r = victim.post("/login/", {"username": "worker", "password": "rightpass1"},
                        HTTP_CF_CONNECTING_IP="203.0.113.9")
        self.assertEqual(r.status_code, 302)        # same account, different IP: fine

    def test_a_successful_sign_in_clears_the_count(self):
        from .throttle import MAX_FAILURES
        c = Client()
        self._bad(c, n=MAX_FAILURES - 1)
        c.post("/login/", {"username": "worker", "password": "rightpass1"},
               HTTP_CF_CONNECTING_IP="203.0.113.9")
        c.post("/logout/")
        self._bad(c, n=MAX_FAILURES - 1)            # counter restarted, still fine
        r = c.post("/login/", {"username": "worker", "password": "rightpass1"},
                   HTTP_CF_CONNECTING_IP="203.0.113.9")
        self.assertEqual(r.status_code, 302)

    def test_client_ip_prefers_the_real_caller_over_the_proxy(self):
        from django.test import RequestFactory
        from .throttle import client_ip
        rf = RequestFactory()
        self.assertEqual(client_ip(rf.get("/", HTTP_CF_CONNECTING_IP="1.2.3.4",
                                          HTTP_X_FORWARDED_FOR="9.9.9.9")), "1.2.3.4")
        self.assertEqual(client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="5.6.7.8, 10.0.0.1")),
                         "5.6.7.8")
        self.assertEqual(client_ip(rf.get("/")), "127.0.0.1")

    def test_a_broken_cache_never_blocks_sign_in(self):
        from unittest.mock import patch
        from . import throttle
        with patch.object(throttle.cache, "get", side_effect=RuntimeError("down")):
            r = Client().post("/login/", {"username": "worker", "password": "rightpass1"},
                              HTTP_CF_CONNECTING_IP="203.0.113.9")
        self.assertEqual(r.status_code, 302)        # fails open


class OffDaysAppearOnTheMonthSheet(TestCase):
    """A day with no check-in used to produce no row at all, so it was invisible
    — you could only spot it by noticing a date missing from the list."""

    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.u = User.objects.create_user("w", password="x")
        self.prof = WorkerProfile.objects.create(user=self.u, branch=self.b,
                                                 full_name="Worker One")
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)
        self.y, self.m = today_bs()

    def _sheet(self):
        return self.c.get(f"/clock/worker/{self.u.id}/?y={self.y}&m={self.m}")

    def _worked(self, d):
        Punch.objects.create(user=self.u, branch=self.b, kind="IN", at=at_hour(d, 9))
        Punch.objects.create(user=self.u, branch=self.b, kind="OUT", at=at_hour(d, 17))

    def test_a_day_with_no_punches_gets_a_row_saying_duty_off_absent(self):
        r = self._sheet()
        off = [x for x in r.context["rows"] if x["off"]]
        self.assertTrue(off)
        self.assertContains(r, "duty off / absent")

    def test_a_worked_day_is_not_marked_off(self):
        today = timezone.localdate()
        self._worked(today)
        rows = self._sheet().context["rows"]
        worked = [x for x in rows if not x["off"]]
        self.assertEqual(len(worked), 1)
        self.assertEqual(worked[0]["total"], "8h 0m")

    def test_future_days_of_this_month_are_not_marked_absent(self):
        """Nobody is absent for a day that has not happened."""
        today = timezone.localdate()
        rows = self._sheet().context["rows"]
        newest = rows[0]
        from .nepdate import parse_bs
        self.assertEqual(parse_bs(newest["by"], newest["bm"], newest["bd"]), today)

    def test_days_before_the_join_date_are_not_marked_absent(self):
        today = timezone.localdate()
        self.prof.join_date = today
        self.prof.save()
        rows = self._sheet().context["rows"]
        self.assertEqual(len(rows), 1)          # only their first day

    def test_off_rows_do_not_change_the_totals(self):
        """Display only — 'present days' and the hour totals must not move."""
        today = timezone.localdate()
        self._worked(today)
        ctx = self._sheet().context
        self.assertEqual(ctx["t_days"], 1)      # one present day, not the whole month
        self.assertEqual(ctx["t_total"], "8h 0m")
        self.assertGreater(len([x for x in ctx["rows"] if x["off"]]), 0)

    def test_an_off_day_still_links_to_the_day_editor(self):
        """The common reason for a gap is a missed punch, so head office needs
        to be able to open that day and type the times in."""
        r = self._sheet()
        off = [x for x in r.context["rows"] if x["off"]][0]
        self.assertContains(
            r, f"/clock/worker/{self.u.id}/day/?y={off['by']}&m={off['bm']}&d={off['bd']}")


class ExportColumnWidths(TestCase):
    """The widths were a hand-written tuple that had drifted: Branch was 6
    characters wide while holding four branch names, and the Summary tuple had
    10 entries for 11 columns so Issues got none."""

    def setUp(self):
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)
        self.by, self.bm = today_bs()
        b1 = Branch.objects.create(name="Falfruit Bhimsengola", lat=27.7, lon=85.3)
        b2 = Branch.objects.create(name="Falfruit Kanibahal", lat=27.8, lon=85.4)
        u = User.objects.create_user("isha", password="x")
        WorkerProfile.objects.create(user=u, branch=b1, full_name="Isha Shrestha",
                                     staff_type=WorkerProfile.REGULAR)
        d = timezone.localdate()
        Punch.objects.create(user=u, branch=b1, kind="IN", at=at_hour(d, 9))
        Punch.objects.create(user=u, branch=b2, kind="OUT", at=at_hour(d, 17))

    def _summary(self):
        r = self.c.get(f"/clock/export/?y={self.by}&m={self.bm}")
        self.assertEqual(r.status_code, 200)
        return load_workbook(BytesIO(r.content))["Summary"]

    def test_every_column_gets_a_width(self):
        ws = self._summary()
        from openpyxl.utils import get_column_letter
        for col in range(1, ws.max_column + 1):
            letter = get_column_letter(col)
            w = ws.column_dimensions[letter].width
            self.assertTrue(w and w > 0, f"column {letter} has no width")

    def test_the_branch_column_fits_its_longest_value(self):
        ws = self._summary()
        longest = max(len(str(c.value)) for c in ws["B"] if c.value)   # B = Branch
        self.assertGreaterEqual(ws.column_dimensions["B"].width, min(longest, 60))

    def test_the_title_row_does_not_stretch_column_a(self):
        """A1 holds a long banner; measuring it would blow out Emp code."""
        ws = self._summary()
        self.assertLess(ws.column_dimensions["A"].width, 30)

    def test_headers_are_frozen_and_filterable(self):
        ws = self._summary()
        self.assertEqual(ws.freeze_panes, "A4")
        self.assertTrue(ws.auto_filter.ref.startswith("A3:"))


class PhoneIsTheIdentifier(TestCase):
    """Phone replaces emp_code as the pointer payroll reads, so it has to be
    unique — otherwise it cannot do the one job it exists for: telling apart
    two staff with the same name."""

    def setUp(self):
        self.b = Branch.objects.create(name="A", lat=27.7, lon=85.3, radius_m=80)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)
        self.by, self.bm = today_bs()
        self.a = User.objects.create_user("a", password="x")
        WorkerProfile.objects.create(user=self.a, branch=self.b,
                                     full_name="Ram Bahadur", phone="9800000001")
        self.b2 = User.objects.create_user("b", password="x")
        WorkerProfile.objects.create(user=self.b2, branch=self.b, full_name="Ram Bahadur")

    def test_phone_appears_in_the_export(self):
        d = timezone.localdate()
        Punch.objects.create(user=self.a, branch=self.b, kind="IN", at=at_hour(d, 9))
        Punch.objects.create(user=self.a, branch=self.b, kind="OUT", at=at_hour(d, 17))
        r = self.c.get(f"/clock/export/?y={self.by}&m={self.bm}")
        ws = load_workbook(BytesIO(r.content))["Summary"]
        self.assertEqual(ws.cell(row=3, column=2).value, "Phone")
        row = next(x for x in ws.iter_rows(min_row=4) if x[0].value == "Ram Bahadur")
        self.assertEqual(row[1].value, "9800000001")

    def test_a_second_worker_cannot_take_the_same_number(self):
        self.c.post(f"/clock/worker/{self.b2.id}/edit/",
                    {"full_name": "Ram Bahadur", "phone": "9800000001"})
        self.b2.profile.refresh_from_db()
        self.assertEqual(self.b2.profile.phone, "")        # refused

    def test_the_refusal_names_who_already_has_it(self):
        r = self.c.post(f"/clock/worker/{self.b2.id}/edit/",
                        {"full_name": "Ram Bahadur", "phone": "9800000001"}, follow=True)
        self.assertContains(r, "already Ram Bahadur&#x27;s number")

    def test_a_worker_can_keep_their_own_number_when_editing(self):
        """The check must exclude the person being edited, or nobody could ever
        save any other field without clearing their phone first."""
        self.c.post(f"/clock/worker/{self.a.id}/edit/",
                    {"full_name": "Ram B. Updated", "phone": "9800000001"})
        self.a.profile.refresh_from_db()
        self.assertEqual(self.a.profile.full_name, "Ram B. Updated")
        self.assertEqual(self.a.profile.phone, "9800000001")

    def test_blank_phones_never_collide(self):
        """Most staff have no number on file; blank must stay allowed for all."""
        c = User.objects.create_user("c", password="x")
        WorkerProfile.objects.create(user=c, branch=self.b, full_name="Third")
        self.c.post(f"/clock/worker/{c.id}/edit/", {"full_name": "Third", "phone": ""})
        c.profile.refresh_from_db()
        self.assertEqual(c.profile.phone, "")

    def test_creating_staff_with_a_taken_number_is_refused(self):
        r = self.c.post("/clock/staff/new/",
                        {"username": "newone", "password": "pass1234",
                         "branch": self.b.id, "phone": "9800000001"})
        self.assertEqual(r.status_code, 200)               # re-rendered with the error
        self.assertContains(r, "already Ram Bahadur&#x27;s number")
        self.assertFalse(User.objects.filter(username="newone").exists())

    def test_creating_staff_with_a_free_number_works(self):
        r = self.c.post("/clock/staff/new/",
                        {"username": "newone", "password": "pass1234",
                         "branch": self.b.id, "phone": "9800000002"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(User.objects.get(username="newone").profile.phone, "9800000002")


class ExportAlignment(TestCase):
    """Numbers centred, long ragged text left — the formatting people applied by
    hand to every sheet before reading it."""

    def setUp(self):
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)
        self.by, self.bm = today_bs()
        b = Branch.objects.create(name="Falfruit Balkot", lat=27.7, lon=85.3)
        u = User.objects.create_user("w", password="x")
        WorkerProfile.objects.create(user=u, branch=b, full_name="Anisha kumari shrestha",
                                     phone="9800000001")
        d = timezone.localdate()
        Punch.objects.create(user=u, branch=b, kind="IN", at=at_hour(d, 9))
        Punch.objects.create(user=u, branch=b, kind="OUT", at=at_hour(d, 17))

    def _wb(self):
        r = self.c.get(f"/clock/export/?y={self.by}&m={self.bm}")
        self.assertEqual(r.status_code, 200)
        return load_workbook(BytesIO(r.content))

    def test_number_columns_are_centred(self):
        ws = self._wb()["Summary"]
        for col in ("D", "E", "F", "G", "H", "I", "J", "K"):     # Present days .. Issues
            self.assertEqual(ws[f"{col}4"].alignment.horizontal, "center", col)

    def test_name_and_branch_stay_left(self):
        ws = self._wb()["Summary"]
        self.assertEqual(ws["A4"].alignment.horizontal, "left")   # Worker
        self.assertEqual(ws["C4"].alignment.horizontal, "left")   # Branch

    def test_headers_are_centred_too(self):
        ws = self._wb()["Summary"]
        self.assertEqual(ws["D3"].alignment.horizontal, "center")

    def test_daily_detail_keeps_the_punch_blocks_left(self):
        ws = self._wb()["Daily detail"]
        self.assertEqual(ws["E2"].alignment.horizontal, "left")   # Check in -> out
        self.assertEqual(ws["A2"].alignment.horizontal, "left")   # Worker
        self.assertEqual(ws["F2"].alignment.horizontal, "center") # Hours


class LongHorizon(TestCase):
    """Things that do not break today but break on a multi-year view."""

    def test_the_bs_calendar_has_years_of_headroom_left(self):
        """An early warning, not a correctness check.

        The BS range comes from nepali-datetime. When the app reaches that
        ceiling it does not crash — month_params() clamps every out-of-range
        month back to the current one, so reports would quietly show the wrong
        period. This starts failing FIVE YEARS before that, while upgrading the
        library is still a calm afternoon's work.

        If this fails: upgrade nepali-datetime (raising the ceiling in
        requirements.txt), re-run the suite, and the range extends by itself —
        nepdate derives it rather than hardcoding it.
        """
        import nepali_datetime as nd
        from .nepdate import YEAR_MAX
        headroom = YEAR_MAX - nd.date.today().year
        self.assertGreater(
            headroom, 5,
            f"only {headroom} BS years left before the date range runs out "
            f"(ceiling {YEAR_MAX}). Upgrade nepali-datetime.")

    def test_the_calendar_range_is_derived_not_hardcoded(self):
        """Upgrading the library must extend the app without a code edit."""
        from .nepdate import YEAR_MAX, month_range_ad
        month_range_ad(YEAR_MAX, 12)                    # the ceiling itself works
        with self.assertRaises(Exception):
            month_range_ad(YEAR_MAX + 1, 12)            # and is genuinely the limit

    def test_every_dependency_has_an_upper_bound(self):
        """An unbounded requirement is how Django 6 removed log_action() and
        silently killed the audit trail. A rebuild years from now must not pull
        the next major version by surprise."""
        import re
        from pathlib import Path
        from django.conf import settings
        req = Path(settings.BASE_DIR) / "requirements.txt"
        unbounded = []
        for line in req.read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip()
            if not line:
                continue
            name = re.split(r"[<>=;\s]", line, 1)[0]
            if "<" not in line:
                unbounded.append(name)
        self.assertEqual(unbounded, [],
                         f"no upper bound on: {', '.join(unbounded)}")

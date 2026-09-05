import json
from datetime import timedelta
from io import BytesIO

from django.contrib.auth.models import User
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from .models import Branch, WorkerProfile, Punch, AttendanceRequest, SiteSettings
from .hours import day_summary
from .nepdate import today_bs, to_bs_parts


def bsd(d, prefix="date"):
    """AD date -> POST dict of BS parts, e.g. {'date_y':.., 'date_m':.., 'date_d':..}."""
    y, m, day = to_bs_parts(d)
    return {f"{prefix}_y": y, f"{prefix}_m": m, f"{prefix}_d": day}


def jpost(client, url, payload):
    return client.post(url, json.dumps(payload), content_type="application/json")


def age_punches(secs=60):
    """Backdate every punch so the next API punch clears the min-gap check."""
    for p in Punch.objects.all():
        Punch.objects.filter(pk=p.pk).update(at=p.at - timedelta(seconds=secs))


class PunchTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name="Duwakot", lat=27.685004, lon=85.405372, radius_m=80)
        self.worker = User.objects.create_user("ram", password="x")
        WorkerProfile.objects.create(user=self.worker, branch=self.branch)
        self.admin = User.objects.create_user("boss", password="x", is_staff=True)
        WorkerProfile.objects.create(user=self.admin, branch=self.branch)
        self.c = Client()
        self.c.force_login(self.worker)

    def test_geofence_inside_ok_outside_rejected(self):
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.685004, "lon": 85.405372})
        self.assertTrue(r.json()["ok"])
        self.assertFalse(Punch.objects.get().flagged)   # verified inside => stored unflagged
        age_punches()   # clear the min-gap window
        # 500m away: hard-rejected, nothing recorded
        r = jpost(self.c, "/clock/punch/", {"kind": "OUT", "lat": 27.6935, "lon": 85.405372})
        self.assertEqual(r.status_code, 403)
        # message now names the branch and the distance
        self.assertIn("you need to be within", r.json()["error"])
        self.assertEqual(Punch.objects.count(), 1)
        # back inside: checkout goes through
        r = jpost(self.c, "/clock/punch/", {"kind": "OUT", "lat": 27.685004, "lon": 85.405372})
        self.assertTrue(r.json()["ok"])
        self.assertEqual(Punch.objects.count(), 2)

    def test_rapid_second_punch_rejected(self):
        jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.685004, "lon": 85.405372})
        r = jpost(self.c, "/clock/punch/", {"kind": "OUT", "lat": 27.685004, "lon": 85.405372})
        self.assertEqual(r.status_code, 429)   # accidental instant checkout blocked
        self.assertEqual(Punch.objects.count(), 1)
        age_punches()
        r = jpost(self.c, "/clock/punch/", {"kind": "OUT", "lat": 27.685004, "lon": 85.405372})
        self.assertTrue(r.json()["ok"])        # after the window it goes through

    def test_double_in_rejected(self):
        jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.685004, "lon": 85.405372})
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.685004, "lon": 85.405372})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(Punch.objects.filter(user=self.worker).count(), 1)

    def test_out_without_in_rejected(self):
        r = jpost(self.c, "/clock/punch/", {"kind": "OUT", "lat": 27.685004, "lon": 85.405372})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(Punch.objects.count(), 0)

    def test_junk_coords_rejected(self):
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": "abc", "lon": []})
        self.assertEqual(r.status_code, 403)      # unverifiable position = no punch
        self.assertEqual(Punch.objects.count(), 0)

    def test_bad_kind_400(self):
        r = jpost(self.c, "/clock/punch/", {"kind": "HACK"})
        self.assertEqual(r.status_code, 400)

    def test_no_coords_rejected(self):
        r = jpost(self.c, "/clock/punch/", {"kind": "IN"})
        self.assertEqual(r.status_code, 403)
        self.assertIn("Turn on location", r.json()["error"])
        self.assertEqual(Punch.objects.count(), 0)

    def test_uncalibrated_branch_rejected_for_branch_staff(self):
        """Branch staff are pinned to their home branch, so an uncalibrated one
        leaves them nowhere to punch. (Regular staff are covered separately in
        MultiBranchTests — they may use any calibrated branch.)"""
        b = Branch.objects.create(name="NewShop")            # no lat/lon yet
        WorkerProfile.objects.filter(user=self.worker).update(
            branch=b, staff_type=WorkerProfile.BRANCH_ONLY)
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.685004, "lon": 85.405372})
        self.assertEqual(r.status_code, 403)
        self.assertIn("No branch location", r.json()["error"])
        self.assertEqual(Punch.objects.count(), 0)

    def test_calibrate_endpoint_is_gone(self):
        """GPS 'set to my current spot' was removed — branch coords are admin-only."""
        self.c.force_login(self.admin)
        self.assertEqual(jpost(self.c, "/clock/calibrate/", {"lat": 1.0, "lon": 2.0}).status_code, 404)


class HourMathTests(TestCase):
    def setUp(self):
        self.b = Branch.objects.create(name="B", lat=1, lon=1)
        self.u = User.objects.create_user("sita", password="x")

    def mk(self, dt, kind):
        return Punch.objects.create(user=self.u, branch=self.b, kind=kind, at=dt)

    def test_break_excluded(self):
        d = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        ps = [self.mk(d, "IN"), self.mk(d + timedelta(hours=4), "OUT"),
              self.mk(d + timedelta(hours=6), "IN"), self.mk(d + timedelta(hours=10), "OUT")]
        s = day_summary(ps)
        self.assertEqual(round(s["worked_min"]), 480)     # 8h, 2h break dropped
        self.assertEqual(round(s["total_min"]), 480)      # no credit — total = worked
        self.assertEqual(round(s["overtime_min"]), 0)
        self.assertFalse(s["open"]); self.assertFalse(s["missed_out"])

    def test_open_block_today_counts_live(self):
        start = timezone.now() - timedelta(hours=2)
        ps = [self.mk(start, "IN")]
        s = day_summary(ps)
        if timezone.localtime(start).date() == timezone.localdate():
            self.assertAlmostEqual(s["worked_min"], 120, delta=2)
            self.assertFalse(s["missed_out"])
        else:   # test running within 2h of midnight: block belongs to yesterday
            self.assertEqual(s["worked_min"], 0)
            self.assertTrue(s["missed_out"])
        self.assertTrue(s["open"])

    def test_forgotten_checkout_yesterday(self):
        ps = [self.mk(timezone.now() - timedelta(days=1), "IN")]
        s = day_summary(ps)
        self.assertEqual(s["worked_min"], 0)   # not silently paid until now
        self.assertTrue(s["missed_out"])


class ReportTests(TestCase):
    def setUp(self):
        self.b1 = Branch.objects.create(name="A", lat=1, lon=1)
        self.b2 = Branch.objects.create(name="B", lat=2, lon=2)
        self.u = User.objects.create_user("ram", password="x")
        WorkerProfile.objects.create(user=self.u, branch=self.b1)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()

    def test_worker_403_on_reports(self):
        self.c.force_login(self.u)
        self.assertEqual(self.c.get("/clock/summary/").status_code, 403)
        self.assertEqual(self.c.get("/clock/monthly/").status_code, 403)

    def test_two_branches_one_day_is_one_row(self):
        d = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        Punch.objects.create(user=self.u, branch=self.b1, kind="IN", at=d)
        Punch.objects.create(user=self.u, branch=self.b1, kind="OUT", at=d + timedelta(hours=4))
        Punch.objects.create(user=self.u, branch=self.b2, kind="IN", at=d + timedelta(hours=5))
        Punch.objects.create(user=self.u, branch=self.b2, kind="OUT", at=d + timedelta(hours=9))
        self.c.force_login(self.staff)
        rows = self.c.get("/clock/summary/").context["rows"]
        self.assertEqual(len(rows), 1)                      # one row, not two
        self.assertEqual(rows[0]["branch"], "A, B")
        self.assertEqual(rows[0]["worked"], "8h 0m")
        self.assertEqual(rows[0]["total"], "8h 0m")

    def test_monthly_junk_params_ok(self):
        self.c.force_login(self.staff)
        for qs in ("?y=abc&m=99", "?y=1&m=0", "?m=13", ""):
            self.assertEqual(self.c.get(f"/clock/monthly/{qs}").status_code, 200)

    def test_drilldown_worker_403(self):
        self.c.force_login(self.u)
        self.assertEqual(self.c.get("/clock/branches/").status_code, 403)
        self.assertEqual(self.c.get(f"/clock/branch/{self.b1.id}/").status_code, 403)
        self.assertEqual(self.c.get(f"/clock/worker/{self.u.id}/").status_code, 403)

    def test_branch_drilldown(self):
        d = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        Punch.objects.create(user=self.u, branch=self.b1, kind="IN", at=d)  # still open => on duty
        self.c.force_login(self.staff)
        r = self.c.get("/clock/branches/")
        self.assertEqual(r.status_code, 200)
        row = next(x for x in r.context["rows"] if x["b"].id == self.b1.id)
        self.assertEqual(row["staff"], 1); self.assertEqual(row["on_duty"], 1)
        r = self.c.get(f"/clock/branch/{self.b1.id}/")
        self.assertEqual(r.status_code, 200)
        wrow = r.context["rows"][0]
        self.assertEqual(wrow["user"].username, "ram")
        self.assertEqual(wrow["status"], "on duty")

    def test_worker_month_detail(self):
        d = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        Punch.objects.create(user=self.u, branch=self.b1, kind="IN", at=d)
        Punch.objects.create(user=self.u, branch=self.b1, kind="OUT", at=d + timedelta(hours=4))
        Punch.objects.create(user=self.u, branch=self.b1, kind="IN", at=d + timedelta(hours=6))
        Punch.objects.create(user=self.u, branch=self.b1, kind="OUT", at=d + timedelta(hours=10))
        self.c.force_login(self.staff)
        by, bm = today_bs()
        r = self.c.get(f"/clock/worker/{self.u.id}/?y={by}&m={bm}")
        self.assertEqual(r.status_code, 200)
        row = r.context["rows"][0]
        self.assertEqual(row["blocks"], ["9:00 AM→1:00 PM", "3:00 PM→7:00 PM"])
        self.assertEqual(row["worked"], "8h 0m")
        self.assertEqual(r.context["t_worked"], "8h 0m")
        self.assertEqual(r.context["t_total"], "8h 0m")
        self.assertEqual(r.context["t_ot"], "0h 0m")
        self.assertEqual(r.context["t_under_days"], 0)

    def test_worker_month_missing_user_404(self):
        self.c.force_login(self.staff)
        self.assertEqual(self.c.get("/clock/worker/99999/").status_code, 404)

    def test_monthly_rollup(self):
        d = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        for day in (0, 1):
            base = d - timedelta(days=day)
            Punch.objects.create(user=self.u, branch=self.b1, kind="IN", at=base)
            Punch.objects.create(user=self.u, branch=self.b1, kind="OUT", at=base + timedelta(hours=8))
        self.c.force_login(self.staff)
        by, bm = today_bs()
        rows = self.c.get(f"/clock/monthly/?y={by}&m={bm}").context["rows"]
        row = next(r for r in rows if r["worker"] == "ram")
        # both days might not land in the same BS month on the 1st; accept 1 or 2 days
        self.assertGreaterEqual(row["days"], 1)
        if row["days"] == 2:
            self.assertEqual(row["worked"], "16h 0m")
            self.assertEqual(row["overtime"], "0h 0m")


class PWATests(TestCase):
    def test_manifest(self):
        r = Client().get("/manifest.webmanifest")
        self.assertEqual(r.status_code, 200)
        data = json.loads(r.content)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(len(data["icons"]), 2)

    def test_service_worker(self):
        r = Client().get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r["Content-Type"])


class StaffManageTests(TestCase):
    """Staff CRUD now has one home: create via /staff/new/, delete via /worker/<id>/delete/."""
    def setUp(self):
        self.b = Branch.objects.create(name="Duwakot", lat=1, lon=1)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)

    def _new(self, **over):
        data = {"username": "gita", "password": "gita1234", "branch": self.b.id}
        data.update(over)
        return self.c.post("/clock/staff/new/", data)

    def test_create_worker(self):
        r = self._new()
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="gita")
        self.assertEqual(u.profile.branch, self.b)
        self.assertTrue(Client().login(username="gita", password="gita1234"))

    def test_create_rejects_bad_input(self):
        self._new(username="x y", password="longenough")
        self._new(username="ok", password="abc")
        self.assertEqual(User.objects.filter(is_staff=False).count(), 0)

    def test_create_duplicate_username(self):
        User.objects.create_user("gita", password="x")
        self._new(username="GITA")
        self.assertEqual(User.objects.filter(username__iexact="gita").count(), 1)

    def test_dormant_keeps_history_then_bring_back(self):
        u = User.objects.create_user("gita", password="gita1234")
        WorkerProfile.objects.create(user=u, branch=self.b)
        Punch.objects.create(user=u, branch=self.b, kind="IN", at=timezone.now())
        self.c.post(f"/clock/worker/{u.id}/dormant/")
        u.refresh_from_db()
        self.assertFalse(u.is_active)                      # can't sign in any more
        self.assertFalse(Client().login(username="gita", password="gita1234"))
        self.assertEqual(Punch.objects.filter(user=u).count(), 1)   # history intact
        self.assertEqual(len(self.c.get(f"/clock/branch/{self.b.id}/").context["rows"]), 0)
        # dormant worker appears in the dormant list, not the active list
        emp = self.c.get("/clock/employees/").context
        self.assertEqual(len(emp["rows"]), 0)
        self.assertEqual(len(emp["dormant"]), 1)
        # bring back
        self.c.post(f"/clock/worker/{u.id}/activate/")
        u.refresh_from_db()
        self.assertTrue(u.is_active)
        self.assertTrue(Client().login(username="gita", password="gita1234"))

    def test_cannot_dormant_staff(self):
        self.c.post(f"/clock/worker/{self.staff.id}/dormant/")
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.is_active)

    def test_worker_cannot_manage(self):
        u = User.objects.create_user("gita", password="gita1234")
        WorkerProfile.objects.create(user=u, branch=self.b)
        c = Client(); c.force_login(u)
        r = c.post("/clock/staff/new/", {"username": "evil", "password": "evil1234", "branch": self.b.id})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(User.objects.filter(username="evil").exists())

    def test_branch_delete_guarded_then_allowed(self):
        # branch with attendance can't be deleted
        u = User.objects.create_user("gita", password="x")
        WorkerProfile.objects.create(user=u, branch=self.b)
        Punch.objects.create(user=u, branch=self.b, kind="IN", at=timezone.now())
        self.c.post(f"/clock/branch/{self.b.id}/delete/")
        self.assertTrue(Branch.objects.filter(pk=self.b.id).exists())
        # an empty branch can
        empty = Branch.objects.create(name="Empty")
        self.c.post(f"/clock/branch/{empty.id}/delete/")
        self.assertFalse(Branch.objects.filter(pk=empty.id).exists())


class DayEditorTests(TestCase):
    def setUp(self):
        self.b = Branch.objects.create(name="Duwakot", lat=1, lon=1)
        self.u = User.objects.create_user("gita", password="x")
        WorkerProfile.objects.create(user=self.u, branch=self.b)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)
        self.url = f"/clock/worker/{self.u.id}/day/save/"
        self.yd = timezone.localdate() - timedelta(days=1)

    def test_one_pair(self):
        r = self.c.post(self.url, {**bsd(self.yd), "time_in": ["09:00"], "time_out": ["17:00"]})
        self.assertEqual(r.status_code, 302)
        ps = list(self.u.punches.order_by("at"))
        self.assertEqual([p.kind for p in ps], ["IN", "OUT"])
        self.assertFalse(any(p.flagged for p in ps))          # admin-entered = approved
        self.assertEqual(round(day_summary(ps)["worked_min"]), 480)

    def test_multiple_pairs_in_one_day(self):
        self.c.post(self.url, {**bsd(self.yd),
                               "time_in": ["09:00", "13:00"], "time_out": ["12:00", "17:00"]})
        ps = list(self.u.punches.order_by("at"))
        self.assertEqual([p.kind for p in ps], ["IN", "OUT", "IN", "OUT"])
        self.assertEqual(round(day_summary(ps)["worked_min"]), 420)   # 3h + 4h, gap dropped

    def test_blank_checkout_kept_as_open(self):
        self.c.post(self.url, {**bsd(self.yd), "time_in": ["09:00"], "time_out": [""]})
        ps = list(self.u.punches.all())
        self.assertEqual([p.kind for p in ps], ["IN"])       # forgot/failed checkout -> open session

    def test_replace_overwrites(self):
        d = self.yd
        old = timezone.make_aware(timezone.datetime.combine(d, timezone.datetime.min.time()))
        Punch.objects.create(user=self.u, branch=self.b, kind="IN", at=old)   # junk 00:00
        self.c.post(self.url, {**bsd(d), "time_in": ["09:00"], "time_out": ["17:00"]})
        ps = list(self.u.punches.filter(at__date=d).order_by("at"))
        self.assertEqual([timezone.localtime(p.at).strftime("%H:%M") for p in ps], ["09:00", "17:00"])

    def test_clear_day(self):
        d = self.yd
        Punch.objects.create(user=self.u, branch=self.b, kind="IN",
                             at=timezone.make_aware(timezone.datetime.combine(d, timezone.datetime.min.time())))
        self.c.post(self.url, {**bsd(d)})   # no pairs -> day cleared
        self.assertEqual(self.u.punches.filter(at__date=d).count(), 0)

    def test_rejects_future_bad_time_and_out_before_in(self):
        self.c.post(self.url, {**bsd(timezone.localdate() + timedelta(days=1)),
                               "time_in": ["09:00"], "time_out": ["17:00"]})   # future
        self.c.post(self.url, {**bsd(self.yd), "time_in": ["25:99"], "time_out": [""]})  # bad time
        self.c.post(self.url, {**bsd(self.yd), "time_in": ["17:00"], "time_out": ["09:00"]})  # out < in
        self.assertEqual(self.u.punches.count(), 0)

    def test_editor_shows_existing_pairs(self):
        d = self.yd
        base = timezone.make_aware(timezone.datetime.combine(d, timezone.datetime.min.time()))
        Punch.objects.create(user=self.u, branch=self.b, kind="IN", at=base.replace(hour=9))
        Punch.objects.create(user=self.u, branch=self.b, kind="OUT", at=base.replace(hour=17))
        y, m, dd = to_bs_parts(d)
        r = self.c.get(f"/clock/worker/{self.u.id}/day/", {"y": y, "m": m, "d": dd})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Work sessions")
        self.assertContains(r, 'value="09:00"')
        self.assertContains(r, 'value="17:00"')

    def test_worker_403(self):
        c = Client(); c.force_login(self.u)
        r = c.post(self.url, {**bsd(self.yd), "time_in": ["09:00"], "time_out": ["17:00"]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.u.punches.count(), 0)


class LandingAndRequestTests(TestCase):
    def setUp(self):
        self.b = Branch.objects.create(name="Duwakot", lat=1, lon=1)
        self.worker = User.objects.create_user("ram", password="x")
        WorkerProfile.objects.create(user=self.worker, branch=self.b)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.yd = timezone.localdate() - timedelta(days=1)

    def test_role_based_landing(self):
        c = Client(); c.force_login(self.staff)
        self.assertEqual(c.get("/", follow=False).url, reverse("dashboard"))
        c2 = Client(); c2.force_login(self.worker)
        self.assertEqual(c2.get("/", follow=False).url, reverse("clock"))

    def test_worker_files_request(self):
        c = Client(); c.force_login(self.worker)
        r = c.post("/clock/request/", {**bsd(self.yd), "time_in": "09:00", "time_out": "17:00", "reason": "no signal"})
        self.assertEqual(r.status_code, 302)
        req = AttendanceRequest.objects.get()
        self.assertEqual(req.user, self.worker); self.assertEqual(req.status, "P")
        self.assertEqual(Punch.objects.count(), 0)   # not recorded until approved

    def test_approve_creates_punches(self):
        ar = AttendanceRequest.objects.create(
            user=self.worker, branch=self.b,
            date=timezone.localdate() - timedelta(days=1),
            time_in=timezone.datetime(2020, 1, 1, 9, 0).time(),
            time_out=timezone.datetime(2020, 1, 1, 17, 0).time())
        c = Client(); c.force_login(self.staff)
        r = c.post(f"/clock/request/{ar.id}/approve/")
        self.assertEqual(r.status_code, 302)
        ar.refresh_from_db()
        self.assertEqual(ar.status, "A"); self.assertEqual(ar.decided_by, self.staff)
        kinds = list(self.worker.punches.order_by("at").values_list("kind", flat=True))
        self.assertEqual(kinds, ["IN", "OUT"])
        self.assertFalse(any(p.flagged for p in self.worker.punches.all()))

    def test_reject_records_no_punch(self):
        ar = AttendanceRequest.objects.create(user=self.worker, date=timezone.localdate(), time_in=timezone.datetime(2020,1,1,9,0).time())
        c = Client(); c.force_login(self.staff)
        c.post(f"/clock/request/{ar.id}/reject/")
        ar.refresh_from_db()
        self.assertEqual(ar.status, "R"); self.assertEqual(Punch.objects.count(), 0)

    def test_requests_list_staff_only(self):
        c = Client(); c.force_login(self.worker)
        self.assertEqual(c.get("/clock/requests/").status_code, 403)

    def test_branch_create_and_worker_edit(self):
        c = Client(); c.force_login(self.staff)
        c.post("/clock/branch/new/", {"name": "Baneshwor", "radius_m": "100"})
        b = Branch.objects.get(name="Baneshwor")
        self.assertEqual(b.radius_m, 100)
        c.post(f"/clock/worker/{self.worker.id}/edit/",
               {"full_name": "Ram Bahadur", "emp_code": "E01", "designation": "Cashier", "phone": "98"})
        self.worker.profile.refresh_from_db()
        self.assertEqual(self.worker.profile.full_name, "Ram Bahadur")
        self.assertEqual(self.worker.profile.name, "Ram Bahadur")

    def test_password_reset(self):
        c = Client(); c.force_login(self.staff)
        c.post(f"/clock/worker/{self.worker.id}/resetpw/", {"password": "newpass1"})
        self.assertTrue(Client().login(username="ram", password="newpass1"))
        # too short is rejected
        c.post(f"/clock/worker/{self.worker.id}/resetpw/", {"password": "x"})
        self.assertFalse(Client().login(username="ram", password="x"))


class CreateManageProfileTests(TestCase):
    def setUp(self):
        self.b = Branch.objects.create(name="Duwakot", lat=1, lon=1)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client(); self.c.force_login(self.staff)

    def test_create_staff_captures_pis(self):
        r = self.c.post("/clock/staff/new/", {"username": "gita", "password": "gita1234",
                                              "branch": self.b.id, "full_name": "Gita K", "designation": "Cashier"})
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="gita")
        self.assertEqual(u.profile.full_name, "Gita K")
        self.assertEqual(u.profile.designation, "Cashier")

    def test_create_staff_page_loads(self):
        self.assertEqual(self.c.get("/clock/staff/new/").status_code, 200)

    def test_profile_nickname(self):
        u = User.objects.create_user("gita", password="gita1234")
        WorkerProfile.objects.create(user=u, branch=self.b, full_name="Gita K")
        c = Client(); c.force_login(u)
        c.post("/clock/profile/", {"nickname": "Gitu"})
        u.profile.refresh_from_db()
        self.assertEqual(u.profile.nickname, "Gitu")
        self.assertEqual(u.profile.punch_name, "Gitu")     # punch page uses nickname
        self.assertEqual(u.profile.name, "Gita K")         # reports keep official name


class DeviceBindingTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name="Duwakot", lat=27.685004, lon=85.405372, radius_m=80)
        self.worker = User.objects.create_user("ram", password="x")
        self.prof = WorkerProfile.objects.create(user=self.worker, branch=self.branch)
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client(); self.c.force_login(self.worker)

    def _punch(self, kind, device):
        return jpost(self.c, "/clock/punch/",
                     {"kind": kind, "lat": 27.685004, "lon": 85.405372, "device": device})

    def test_first_device_auto_binds(self):
        r = self._punch("IN", "devA")
        self.assertTrue(r.json()["ok"])
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.device_id, "devA")

    def test_different_device_blocked_but_not_auto_requested(self):
        self._punch("IN", "devA")            # binds devA
        r = self._punch("OUT", "devB")       # a different phone
        self.assertEqual(r.status_code, 403)
        self.assertIn("registered", r.json()["error"].lower())
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.device_id, "devA")        # unchanged
        self.assertEqual(self.prof.pending_device_id, "")    # NOT auto-queued

    def test_device_check_never_queues(self):
        self.assertEqual(jpost(self.c, "/clock/device-check/", {"device": "d1"}).json()["status"], "ok")
        self.assertEqual(jpost(self.c, "/clock/device-check/", {"device": "d2"}).json()["status"], "new")
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.pending_device_id, "")    # checking never sends a request

    def test_explicit_request_queues_it(self):
        self._punch("IN", "devA")            # binds devA
        r = jpost(self.c, "/clock/device-request/", {"device": "devB"})
        self.assertEqual(r.json()["status"], "pending")
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.pending_device_id, "devB")
        # now a check reports 'pending', not 'new'
        self.assertEqual(jpost(self.c, "/clock/device-check/", {"device": "devB"}).json()["status"], "pending")

    def test_approve_makes_new_device_primary(self):
        self.prof.device_id = "devA"; self.prof.pending_device_id = "devB"; self.prof.save()
        sc = Client(); sc.force_login(self.staff)
        sc.post(f"/clock/device/{self.worker.id}/approve/")
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.device_id, "devB")
        self.assertEqual(self.prof.pending_device_id, "")
        # now the new device can punch, and the old one is blocked
        self.assertTrue(self._punch("IN", "devB").json()["ok"])

    def test_reject_keeps_old_device(self):
        self.prof.device_id = "devA"; self.prof.pending_device_id = "devB"; self.prof.save()
        sc = Client(); sc.force_login(self.staff)
        sc.post(f"/clock/device/{self.worker.id}/reject/")
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.device_id, "devA")
        self.assertEqual(self.prof.pending_device_id, "")

    def test_device_approve_staff_only(self):
        self.assertEqual(self.c.post(f"/clock/device/{self.worker.id}/approve/").status_code, 403)


class ExportTests(TestCase):
    def setUp(self):
        self.b1 = Branch.objects.create(name="A", lat=1, lon=1)
        self.b2 = Branch.objects.create(name="B", lat=2, lon=2)
        self.u1 = User.objects.create_user("ram", password="x")
        self.u2 = User.objects.create_user("sita", password="x")
        WorkerProfile.objects.create(user=self.u1, branch=self.b1)
        WorkerProfile.objects.create(user=self.u2, branch=self.b2)
        d = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        for u, b in ((self.u1, self.b1), (self.u2, self.b2)):
            Punch.objects.create(user=u, branch=b, kind="IN", at=d)
            Punch.objects.create(user=u, branch=b, kind="OUT", at=d + timedelta(hours=8))
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.c = Client()
        self.c.force_login(self.staff)
        self.by, self.bm = today_bs()

    def _workbook(self, url):
        from openpyxl import load_workbook
        r = self.c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        return load_workbook(BytesIO(r.content))

    def _names(self, ws):
        return [row[0].value for row in ws.iter_rows(min_row=4)]   # col 0 = Worker

    def test_export_all(self):
        wb = self._workbook(f"/clock/export/?y={self.by}&m={self.bm}")
        ws = wb["Summary"]
        self.assertIn("ram", self._names(ws)); self.assertIn("sita", self._names(ws))
        # cols: 0 Worker, 1 Phone, 2 Branch, 3 Present days, 4 Hours, 5 Hours (number)
        ram = next(r for r in ws.iter_rows(min_row=4) if r[0].value == "ram")
        self.assertEqual(ram[4].value, "8h 0m")     # hours text
        self.assertEqual(ram[5].value, 8.0)         # hours number for salary math
        self.assertIn("Daily detail", wb.sheetnames)

    def test_export_branch_scope(self):
        wb = self._workbook(f"/clock/export/?y={self.by}&m={self.bm}&branch={self.b1.id}")
        names = self._names(wb["Summary"])
        self.assertIn("ram", names); self.assertNotIn("sita", names)

    def test_export_worker_scope(self):
        wb = self._workbook(f"/clock/export/?y={self.by}&m={self.bm}&worker={self.u2.id}")
        self.assertEqual(self._names(wb["Summary"]), ["sita"])

    def test_export_worker_403(self):
        c = Client(); c.force_login(self.u1)
        self.assertEqual(c.get(f"/clock/export/?y={self.by}&m={self.bm}").status_code, 403)


class MultiBranchTests(TestCase):
    """Regular staff may punch anywhere and the branch is recorded; branch staff
    are pinned to their home branch."""

    def setUp(self):
        self.home = Branch.objects.create(name="Home", lat=27.7000, lon=85.3000, radius_m=80)
        self.other = Branch.objects.create(name="Other", lat=27.8000, lon=85.4000, radius_m=80)
        self.dead = Branch.objects.create(name="Uncalibrated")      # no lat/lon
        self.w = User.objects.create_user("multi", password="x")
        self.prof = WorkerProfile.objects.create(user=self.w, branch=self.home)
        self.c = Client()
        self.c.force_login(self.w)

    def test_regular_staff_may_punch_at_another_branch(self):
        self.prof.staff_type = WorkerProfile.REGULAR
        self.prof.save()
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.8000, "lon": 85.4000})
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["branch"], "Other")
        p = Punch.objects.get()
        self.assertEqual(p.branch, self.other)      # recorded where they actually were
        self.assertTrue(p.away)                     # and marked as away from home

    def test_branch_staff_may_not_punch_elsewhere(self):
        self.prof.staff_type = WorkerProfile.BRANCH_ONLY
        self.prof.save()
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.8000, "lon": 85.4000})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Punch.objects.count(), 0)

    def test_uncalibrated_branches_are_never_punchable(self):
        self.prof.staff_type = WorkerProfile.REGULAR
        self.prof.save()
        self.assertNotIn(self.dead, self.prof.allowed_branches())

    def test_nearest_branch_wins_when_two_overlap(self):
        """Two branches close together: the punch must land on the nearer one."""
        near = Branch.objects.create(name="Near", lat=27.70005, lon=85.30005, radius_m=500)
        self.prof.staff_type = WorkerProfile.REGULAR
        self.prof.save()
        from .views.worker import nearest_branch
        b, _ = nearest_branch(self.prof.allowed_branches(), 27.70005, 85.30005)
        self.assertEqual(b, near)

    def test_home_branch_wins_when_fences_overlap(self):
        """Two branches close enough that both fences cover the worker, with the
        OTHER one nearer. Their own branch must still be the one recorded."""
        from .views.worker import nearest_branch
        self.prof.staff_type = WorkerProfile.REGULAR
        self.prof.save()
        # worker stands 20m north of home; the overlapping branch is centred
        # exactly where they stand, so it is strictly nearer than home
        here_lat, here_lon = 27.70018, 85.3000
        overlap = Branch.objects.create(name="Overlap", lat=here_lat, lon=here_lon,
                                        radius_m=500)
        opts = self.prof.allowed_branches()

        without, d1 = nearest_branch(opts, here_lat, here_lon)
        self.assertEqual(without, overlap)          # plain nearest picks the neighbour

        with_pref, d2 = nearest_branch(opts, here_lat, here_lon,
                                       prefer_id=self.home.id)
        self.assertEqual(with_pref, self.home)      # preference pulls it back home
        self.assertGreater(d2, d1)                  # even though home is further away

    def test_walking_to_another_branch_still_resolves_there(self):
        """The preference must not trap them at home when they genuinely leave."""
        from .views.worker import nearest_branch
        self.prof.staff_type = WorkerProfile.REGULAR
        self.prof.save()
        b, _ = nearest_branch(self.prof.allowed_branches(), 27.8000, 85.4000,
                              prefer_id=self.home.id)
        self.assertEqual(b, self.other)

    def test_punch_api_records_home_when_fences_overlap(self):
        self.prof.staff_type = WorkerProfile.REGULAR
        self.prof.save()
        Branch.objects.create(name="Overlap", lat=27.70018, lon=85.3000, radius_m=500)
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.70018, "lon": 85.3000})
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["branch"], "Home")
        self.assertEqual(Punch.objects.get().branch, self.home)

    def test_day_moved_detects_cross_branch_shift(self):
        from .hours import day_moved
        now = timezone.now()
        same = [Punch.objects.create(user=self.w, branch=self.home, kind="IN",
                                    at=now - timedelta(hours=4)),
                Punch.objects.create(user=self.w, branch=self.home, kind="OUT",
                                     at=now - timedelta(hours=1))]
        self.assertFalse(day_moved(same))
        same[1].branch = self.other
        same[1].save()
        self.assertTrue(day_moved(same))

    def test_extra_branch_grants_access_to_branch_staff(self):
        self.prof.staff_type = WorkerProfile.BRANCH_ONLY
        self.prof.save()
        self.prof.extra_branches.add(self.other)
        r = jpost(self.c, "/clock/punch/", {"kind": "IN", "lat": 27.8000, "lon": 85.4000})
        self.assertTrue(r.json()["ok"])
        self.assertEqual(Punch.objects.get().branch, self.other)


class DeletionSafetyTests(TestCase):
    """Deleting a staff account must not destroy payroll history."""

    def setUp(self):
        self.b = Branch.objects.create(name="B", lat=27.7, lon=85.3, radius_m=80)
        self.w = User.objects.create_user("gone", password="x")
        WorkerProfile.objects.create(user=self.w, branch=self.b, full_name="Gone Person",
                                     emp_code="E9")

    def test_delete_user_keeps_punches_with_frozen_name(self):
        p = Punch.objects.create(user=self.w, branch=self.b, kind="IN")
        self.w.delete()
        p.refresh_from_db()
        self.assertIsNone(p.user_id)                    # detached, not deleted
        self.assertEqual(p.worker_name, "Gone Person")  # still identifiable
        self.assertEqual(p.worker_code, "E9")
        self.assertEqual(p.display_name, "Gone Person")

    def test_snapshot_is_stamped_on_create(self):
        p = Punch.objects.create(user=self.w, branch=self.b, kind="IN")
        self.assertEqual(p.worker_name, "Gone Person")

    def test_reports_survive_a_deleted_worker(self):
        Punch.objects.create(user=self.w, branch=self.b, kind="IN")
        self.w.delete()
        admin = User.objects.create_user("boss2", password="x", is_staff=True)
        c = Client(); c.force_login(admin)
        for url in ("/clock/summary/", "/clock/monthly/", "/clock/dashboard/"):
            self.assertEqual(c.get(url).status_code, 200, url)


class RequestValidationTests(TestCase):
    """A request the approver can never accept must not be accepted from the worker."""

    def setUp(self):
        self.b = Branch.objects.create(name="B", lat=27.7, lon=85.3, radius_m=80)
        self.w = User.objects.create_user("req", password="x")
        WorkerProfile.objects.create(user=self.w, branch=self.b)
        self.admin = User.objects.create_user("boss3", password="x", is_staff=True)
        self.c = Client(); self.c.force_login(self.w)
        self.day = timezone.localdate() - timedelta(days=3)

    def _post(self, **extra):
        return self.c.post("/clock/request/", {**bsd(self.day), "reason": "t", **extra})

    def test_checkout_only_with_no_checkin_is_refused_at_submit(self):
        r = self._post(time_in="", time_out="17:00")
        self.assertContains(r, "no check-in on record")
        self.assertEqual(AttendanceRequest.objects.count(), 0)

    def test_duplicate_pending_request_blocked(self):
        self._post(time_in="09:00", time_out="17:00")
        r = self._post(time_in="09:00", time_out="17:00")
        self.assertContains(r, "already have a request waiting")
        self.assertEqual(AttendanceRequest.objects.filter(status="P").count(), 1)

    def test_checkout_only_allowed_when_a_checkin_is_open(self):
        """The one case where a lone check-out DOES make sense."""
        at = timezone.make_aware(timezone.datetime.combine(
            self.day, timezone.datetime.min.time()).replace(hour=9))
        Punch.objects.create(user=self.w, branch=self.b, kind="IN", at=at)
        self._post(time_in="", time_out="17:00")
        self.assertEqual(AttendanceRequest.objects.count(), 1)

    def test_approval_writes_punches(self):
        self._post(time_in="09:00", time_out="17:00")
        req = AttendanceRequest.objects.get()
        ca = Client(); ca.force_login(self.admin)
        ca.post(f"/clock/request/{req.id}/approve/")
        req.refresh_from_db()
        self.assertEqual(req.status, "A")
        self.assertEqual(Punch.objects.filter(user=self.w, at__date=self.day).count(), 2)


class SiteSettingsTests(TestCase):
    def test_singleton_never_duplicates(self):
        a = SiteSettings.load()
        b = SiteSettings.objects.create(company_name="Second")
        self.assertEqual(SiteSettings.objects.count(), 1)
        self.assertEqual(a.pk, b.pk)

    def test_delete_is_refused(self):
        s = SiteSettings.load()
        s.delete()
        self.assertTrue(SiteSettings.objects.filter(pk=s.pk).exists())

    def test_policy_numbers_reach_the_punch_page(self):
        s = SiteSettings.load()
        s.reveal_ms = 1234
        s.save()
        b = Branch.objects.create(name="B", lat=27.7, lon=85.3, radius_m=80)
        w = User.objects.create_user("cfg", password="x")
        WorkerProfile.objects.create(user=w, branch=b)
        c = Client(); c.force_login(w)
        self.assertContains(c.get("/clock/"), "REVEAL=1234")

    def test_duty_minutes_drive_the_hour_math(self):
        s = SiteSettings.load()
        s.duty_minutes = 600
        s.save()
        from .hours import duty_minutes
        self.assertEqual(duty_minutes(), 600)


class ManualDayBranchTests(TestCase):
    """Manual entries and day edits must record where the person actually
    worked, not their home branch — regular staff may work anywhere."""

    def setUp(self):
        self.home = Branch.objects.create(name="Home", lat=27.70, lon=85.30, radius_m=80)
        self.other = Branch.objects.create(name="Other", lat=27.80, lon=85.40, radius_m=80)
        self.w = User.objects.create_user("mb", password="x")
        self.prof = WorkerProfile.objects.create(user=self.w, branch=self.home,
                                                 staff_type=WorkerProfile.REGULAR)
        self.admin = User.objects.create_user("boss4", password="x", is_staff=True)
        self.c = Client(); self.c.force_login(self.admin)
        self.day = timezone.localdate() - timedelta(days=5)

    def _at(self, hour):
        return timezone.make_aware(timezone.datetime.combine(
            self.day, timezone.datetime.min.time()).replace(hour=hour))

    def test_editing_times_does_not_relocate_the_day(self):
        """Bug B: the day editor used to wipe the day and rewrite it against the
        HOME branch, silently moving a day worked elsewhere."""
        Punch.objects.create(user=self.w, branch=self.other, kind="IN", at=self._at(9))
        Punch.objects.create(user=self.w, branch=self.other, kind="OUT", at=self._at(17))
        by, bm, bd = to_bs_parts(self.day)
        self.c.post(f"/clock/worker/{self.w.id}/day/save/", {
            "date_y": by, "date_m": bm, "date_d": bd,
            "time_in": ["09:30"], "time_out": ["17:30"],
        })
        day = list(Punch.objects.filter(user=self.w, at__date=self.day).order_by("at"))
        self.assertEqual(len(day), 2)
        self.assertEqual(timezone.localtime(day[0].at).hour, 9)
        self.assertEqual(timezone.localtime(day[0].at).minute, 30)   # time did change
        for p in day:
            self.assertEqual(p.branch, self.other)                   # branch did NOT

    def test_approved_request_uses_the_branch_on_the_request(self):
        """Bug A: a manual day for roving staff used to land on the home branch."""
        req = AttendanceRequest.objects.create(
            user=self.w, branch=self.other, date=self.day,
            time_in=timezone.datetime.min.time().replace(hour=9),
            time_out=timezone.datetime.min.time().replace(hour=17))
        self.c.post(f"/clock/request/{req.id}/approve/")
        req.refresh_from_db()
        self.assertEqual(req.status, "A")
        made = Punch.objects.filter(user=self.w, at__date=self.day)
        self.assertEqual(made.count(), 2)
        for p in made:
            self.assertEqual(p.branch, self.other)

    def test_falls_back_to_home_branch_when_nothing_says_otherwise(self):
        from .views.manage import apply_manual_day
        ok, msg = apply_manual_day(self.w, self.day, "09:00", "17:00")
        self.assertTrue(ok, msg)
        for p in Punch.objects.filter(user=self.w, at__date=self.day):
            self.assertEqual(p.branch, self.home)

    def test_closing_an_open_day_keeps_that_days_branch(self):
        """An open check-in at Other, closed later, must stay at Other."""
        Punch.objects.create(user=self.w, branch=self.other, kind="IN", at=self._at(9))
        from .views.manage import apply_manual_day
        ok, msg = apply_manual_day(self.w, self.day, "", "17:00")
        self.assertTrue(ok, msg)
        out = Punch.objects.get(user=self.w, at__date=self.day, kind="OUT")
        self.assertEqual(out.branch, self.other)

    def test_multi_branch_worker_gets_a_branch_picker(self):
        cw = Client(); cw.force_login(self.w)
        self.assertContains(cw.get("/clock/request/"), "Which branch were you at?")

    def test_branch_only_worker_gets_no_picker(self):
        self.prof.staff_type = WorkerProfile.BRANCH_ONLY
        self.prof.save()
        cw = Client(); cw.force_login(self.w)
        self.assertNotContains(cw.get("/clock/request/"), "Which branch were you at?")


class RoleSeparationTests(TestCase):
    """Admin accounts do admin only; staff accounts check in only."""
    def setUp(self):
        self.b = Branch.objects.create(name="B", lat=27.685004, lon=85.405372, radius_m=80)
        self.worker = User.objects.create_user("ram2", password="x")
        WorkerProfile.objects.create(user=self.worker, branch=self.b)
        self.admin = User.objects.create_user("boss9", password="x", is_staff=True)

    def test_admin_bounced_off_checkin_pages(self):
        c = Client(); c.force_login(self.admin)
        for url in ("/clock/", "/clock/profile/", "/clock/request/"):
            r = c.get(url)
            self.assertEqual(r.status_code, 302)
            self.assertEqual(r.url, reverse("dashboard"))

    def test_admin_cannot_punch_via_api(self):
        c = Client(); c.force_login(self.admin)
        r = jpost(c, "/clock/punch/", {"kind": "IN", "lat": 27.685004, "lon": 85.405372, "device": "d"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Punch.objects.count(), 0)

    def test_worker_still_reaches_checkin(self):
        c = Client(); c.force_login(self.worker)
        self.assertEqual(c.get("/clock/").status_code, 200)

    def test_worker_blocked_from_admin_pages(self):
        c = Client(); c.force_login(self.worker)
        self.assertEqual(c.get("/clock/dashboard/").status_code, 403)
